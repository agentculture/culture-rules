"""How a step attempt of the run-agent actor ends when no answer named its run (0.50.0).

Three behaviours, each run end to end through ``RunAgentActor.invoke``, the engine's retry
handling and the node's hooks, against a fake core on a Unix socket:

* a submit answered outside the contract is a lost answer: the step is blocked, the same
  attempt asks again with the same key, and the core's replay names the run;
* an attempt whose first run deadline passes while the step is blocked ends by the rule for an
  unknown outcome: retryable when no try reached the core, otherwise only when the step is
  declared idempotent (``config.idempotent``), which is also checked for a run that ends
  ``unknown``;
* an attempt keeps the machine and socket of its record: a repeat goes to the record's socket,
  and a repeat on another machine submits nothing.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from culture_rules.actors import run_agent as ra
from culture_rules.actors import run_agent_hooks as hooks
from culture_rules.actors import run_records as rr
from culture_rules.actors.agents_client import CoreUnavailable, _describe
from culture_rules.actors.run_mapping import DEADLINE_MARGIN_S
from culture_rules.engine.actorport import BLOCKED, FAILED, InvocationContext
from culture_rules.engine.runs import BLOCKED_RETRY_S, Containment
from culture_rules.model.actor import Actor
from culture_rules.model.common import RetryPolicy
from tests.actors.agents_contract import fixture
from tests.actors.fake_agents_core import FakeAgentsCore, remove_dir, short_socket_dir
from tests.actors.run_agent_rig import (
    ACTOR_ID,
    COMMIT,
    HOST,
    KIND,
    OTHER_HOST,
    PR,
    SHA,
    WORK,
    Rig,
)
from tests.actors.stateful_agents_core import RunBook

STATUS, WAITING, SUCCEEDED, FAILED_STATUS = "status", "waiting", "succeeded", "failed"
AGENT_RUN_ID, ATTEMPT, BODY = "agent_run_id", "attempt", "body"
TERMINAL_STATE, MESSAGE = "terminal_state", "message"
REACHED, LAST_TRY = "submit_may_have_reached", "submit_last_try"
RUNS, POST = "/v1/runs", "POST"
KEY = "idempotency_key"
TIMEOUT_S = 600
PAST_RUN_DEADLINE_S = TIMEOUT_S - DEADLINE_MARGIN_S + 1
RETRY = RetryPolicy(max_attempts=3, backoff_s=0.0)
IDEMPOTENT = {"idempotent": True}


@pytest.fixture
def rig():
    built = Rig()
    try:
        yield built
    finally:
        built.close()


@pytest.fixture
def node(rig):
    return rig.node()


def submits(rig) -> list[dict]:
    return rig.fake.seen(POST, RUNS)


def records_by_attempt(rig) -> dict[int, dict]:
    return {r[ATTEMPT]: r for r in rig.records()}


def garble_submits(rig, answer: tuple[int, object], times: int) -> None:
    """The core acts on the next ``times`` submits (it may make the run) but answers each with
    ``answer``, which does not fit the contract."""
    book, left = rig.book, {"n": times}

    def handler(method, path, body):
        real = book(method, path, body)
        if method == POST and path == RUNS and left["n"] > 0:
            left["n"] -= 1
            return answer
        return real

    rig.fake.handler = handler


def owner_cancel(rig, node, run_id: str) -> None:
    Containment(rig.base, clock=rig.clock).cancel(run_id, "ops")
    node.run_once()


# -- A1: a submit answered outside the contract --------------------------------------------

OUTSIDE = [
    pytest.param((201, {"queued": True}), id="no-run"),
    pytest.param((201, {"run": {"state": "queued"}}), id="run-without-id"),
    pytest.param((201, ["not", "an", "object"]), id="not-an-object"),
    pytest.param((500, "the core crashed"), id="untyped-error"),
]


@pytest.mark.parametrize("answer", OUTSIDE)
def test_an_answer_outside_the_contract_is_a_lost_answer_and_the_replay_names_the_run(
    rig, node, answer
) -> None:
    garble_submits(rig, answer, times=1)
    run_id = rig.start(node)
    assert rig.work(run_id)[STATUS] == BLOCKED
    assert len(rig.book.runs) == 1  # the core made the run before its answer went wrong
    record = rig.record()
    assert record[STATUS] == rr.SUBMITTING  # not closed: the run may exist
    assert record[AGENT_RUN_ID] is None
    assert record[REACHED] is True
    assert record[LAST_TRY] == ra.OUTSIDE_CONTRACT_TRY
    rig.advance(BLOCKED_RETRY_S + 1)
    node.run_once()
    agent_run = rig.agent_run()
    assert len(rig.book.runs) == 1
    assert rig.work(run_id)[STATUS] == WAITING
    assert rig.work(run_id)[ATTEMPT] == 1
    assert rig.record()[AGENT_RUN_ID] == agent_run
    first, second = (p[BODY] for p in submits(rig))
    assert second == first  # same key, same request
    assert rig.tokens.read(agent_run) is None  # a replay carries no token
    owner_cancel(rig, node, run_id)
    (cancel,) = rig.cancels(agent_run)
    assert cancel[BODY]["without_token"] is True
    assert "run_token" not in cancel[BODY]


@pytest.mark.parametrize("idempotent", [False, True], ids=["not-idempotent", "idempotent"])
def test_answers_outside_the_contract_until_the_deadline_fail_the_step_saying_so(
    rig, node, idempotent
) -> None:
    garble_submits(rig, (201, {"queued": True}), times=1000)
    config = IDEMPOTENT if idempotent else None
    run_id = rig.start(node, timeout_s=TIMEOUT_S, retry=RETRY, config=config)
    assert rig.work(run_id)[STATUS] == BLOCKED
    rig.advance(PAST_RUN_DEADLINE_S)
    node.run_once()
    work = rig.work(run_id)
    first = records_by_attempt(rig)[1]
    assert first[AGENT_RUN_ID] is None
    if idempotent:  # a new attempt with a new key, still answered outside the contract
        assert work[ATTEMPT] == 2
        keys = {p[BODY][KEY] for p in submits(rig)}
        assert len(keys) == 2
    else:
        assert work[STATUS] == FAILED_STATUS
        assert work[ATTEMPT] == 1
        assert "did not fit the contract" in work["error"][MESSAGE]
        assert "may have reached the core" in work["error"][MESSAGE]
    node.run_once()  # the attempt is over: its record, with no run id, is closed
    assert records_by_attempt(rig)[1][TERMINAL_STATE] == hooks.ABANDONED


# -- A2: the attempt's first run deadline passes while the step is blocked -----------------


def test_a_core_down_through_the_deadline_starts_a_new_attempt_that_submits(rig, node) -> None:
    rig.fake.stop()  # no socket: no try can reach the core
    run_id = rig.start(node, timeout_s=TIMEOUT_S, retry=RETRY)
    assert rig.work(run_id)[STATUS] == BLOCKED
    first_deadline = rig.record()["deadline"]
    assert rig.record()[REACHED] is False
    rig.advance(PAST_RUN_DEADLINE_S)
    node.run_once()
    work = rig.work(run_id)
    assert work[ATTEMPT] == 2  # retryable: the core never saw attempt 1
    assert work[STATUS] == BLOCKED  # still down
    first = records_by_attempt(rig)[1]
    assert first[STATUS] == rr.TERMINAL
    assert first[TERMINAL_STATE] == ra.NOT_SUBMITTED
    rig.fake.start()
    rig.advance(BLOCKED_RETRY_S + 1)
    node.run_once()
    assert rig.work(run_id)[STATUS] == WAITING
    (post,) = submits(rig)
    assert post[BODY][KEY] == ra.submit_key(run_id, WORK, 2)  # a new key
    assert post[BODY]["deadline"] != first_deadline  # and a new deadline
    rig.book.finish(rig.agent_run(), SUCCEEDED, commits=[COMMIT])
    node.run_once()
    node.run_once()
    assert rig.work(run_id)[STATUS] == SUCCEEDED


@pytest.mark.parametrize("idempotent", [False, True], ids=["not-idempotent", "idempotent"])
def test_a_lost_answer_through_the_deadline_is_retried_only_when_idempotent(
    rig, node, idempotent
) -> None:
    rig.fake.post_stalls = [0.5] * 3  # attempt 1's submit takes effect; every answer is lost
    config = IDEMPOTENT if idempotent else None
    run_id = rig.start(node, timeout_s=TIMEOUT_S, retry=RETRY, config=config)
    assert rig.work(run_id)[STATUS] == BLOCKED
    assert rig.record()[REACHED] is True
    assert rig.record()[LAST_TRY] == ra.UNANSWERED_TRY
    rig.advance(PAST_RUN_DEADLINE_S)
    node.run_once()
    work = rig.work(run_id)
    if idempotent:
        assert work[ATTEMPT] == 2
        assert work[STATUS] == WAITING
        assert len(rig.book.runs) == 2  # attempt 1's run timed out; attempt 2 has its own
    else:
        assert work[STATUS] == FAILED_STATUS
        assert work[ATTEMPT] == 1
        assert work["error"][MESSAGE].startswith("unanswered:")
        assert len(rig.book.runs) == 1


@pytest.mark.parametrize("idempotent", [False, True], ids=["not-idempotent", "idempotent"])
def test_a_run_that_ends_unknown_is_retried_only_when_idempotent(rig, node, idempotent) -> None:
    config = IDEMPOTENT if idempotent else None
    run_id = rig.start(node, retry=RETRY, config=config)
    rig.book.finish(rig.agent_run(), "unknown")
    node.run_once()
    node.run_once()
    work = rig.work(run_id)
    if idempotent:
        assert work[ATTEMPT] == 2
        assert len(rig.book.runs) == 2
    else:
        assert work[STATUS] == FAILED_STATUS
        assert work[ATTEMPT] == 1
        assert work["error"][MESSAGE].startswith("unknown:")
        assert len(rig.book.runs) == 1


def test_the_client_tells_a_try_that_never_connected_from_one_that_may_have_reached(
    rig,
) -> None:
    client = rig.client()
    client.connect()  # the version read is cached: the submit's own tries meet the outage
    rig.fake.stop()
    with pytest.raises(CoreUnavailable) as never:
        client.submit("a", "h", "/r", "t", idempotency_key="culture-rules.test-never")
    assert getattr(never.value, ra.MAY_HAVE_REACHED) is False
    rig.fake.start()
    rig.fake.post_stalls = [0.5] * 3
    with pytest.raises(CoreUnavailable) as lost:
        client.submit("a", "h", "/r", "t", idempotency_key="culture-rules.test-lost")
    assert getattr(lost.value, ra.MAY_HAVE_REACHED) is True


def test_one_try_that_may_have_reached_makes_the_whole_request_reached(rig) -> None:
    client = rig.client()
    path, key = str(rig.fake.socket_path), "culture-rules.test-mixed"
    client._retry_wait(CoreUnavailable(path, "timed out"), key, last=False)
    gone = CoreUnavailable(path, _describe(FileNotFoundError()))
    with pytest.raises(CoreUnavailable):
        client._retry_wait(gone, key, last=True)
    assert getattr(gone, ra.MAY_HAVE_REACHED) is True


# -- A3: an attempt keeps its machine and its socket ----------------------------------------


def _socket_following_factory(rig):
    """The production factory's shape: the client from the document's ``socket_path``."""

    def factory(actor):
        adapter = ra.RunAgentActor(
            rig.store,
            agent_id=actor.params["agent_id"],
            harness=actor.params["harness"],
            checkouts=actor.params["checkouts"],
            caller=actor.params["caller"],
            actor_id=actor.id,
            socket_path=actor.params.get("socket_path") or str(rig.fake.socket_path),
            tokens=rig.tokens,
            clock=rig.clock,
            request_timeout=0.3,
        )
        rig.adapters.append(adapter)
        return adapter

    return factory


def test_a_blocked_repeat_after_a_socket_edit_goes_to_the_records_socket(rig) -> None:
    other_dir = short_socket_dir()
    other = FakeAgentsCore(other_dir / "core.sock")
    other.handler = RunBook(rig.clock, known_commits={SHA})
    try:
        node = rig.node(adapters={"agent": _socket_following_factory(rig)})
        rig.fake.post_stalls = [0.5] * 3  # the run is made; every answer is lost
        run_id = rig.start(node)
        assert rig.work(run_id)[STATUS] == BLOCKED
        rig.advance(1)  # a later write: the node's router rebuilds the actor from it
        doc = rig.base.get("actors", ACTOR_ID)
        doc["params"]["socket_path"] = str(other.socket_path)  # the document is edited
        rig.base.put("actors", doc)
        rig.advance(BLOCKED_RETRY_S)
        node.run_once()
        assert rig.adapters[-1].client.path == str(other.socket_path)  # rebuilt from the edit
        assert other.requests == []  # nothing went to the newly named core
        assert rig.work(run_id)[STATUS] == WAITING
        assert rig.record()[AGENT_RUN_ID] == rig.agent_run()
        assert rig.record()["socket"] == str(rig.fake.socket_path)
    finally:
        other.close()
        remove_dir(other_dir)


def test_a_blocked_attempt_whose_actor_moved_fails_and_the_next_runs_on_the_new_machine(
    rig, node
) -> None:
    rig.fake.stop()
    run_id = rig.start(node, retry=RETRY)
    assert rig.work(run_id)[STATUS] == BLOCKED
    rig.put_actor(machine_name=OTHER_HOST)  # pinned to another machine while blocked
    rig.fake.start()
    elsewhere = rig.node(OTHER_HOST)
    rig.advance(BLOCKED_RETRY_S + 1)
    elsewhere.run_once()
    work = rig.work(run_id)
    assert work[ATTEMPT] == 2  # attempt 1 never reached a core: retryable
    assert work[STATUS] == WAITING
    by_attempt = records_by_attempt(rig)
    assert by_attempt[1]["machine"] == HOST
    # no try of attempt 1 reached a core: the new machine closes its record at once
    assert by_attempt[1][STATUS] == rr.TERMINAL
    assert by_attempt[1][TERMINAL_STATE] == ra.NOT_SUBMITTED
    assert by_attempt[2]["machine"] == OTHER_HOST
    assert len(rig.book.runs) == 1
    rig.book.finish(rig.agent_run(), SUCCEEDED, commits=[COMMIT])
    elsewhere.run_once()
    elsewhere.run_once()
    assert rig.work(run_id)[STATUS] == SUCCEEDED


def test_the_old_machine_cancels_the_run_of_a_moved_actors_attempt_with_its_token(
    rig, node
) -> None:
    run_id = rig.start(node)
    agent_run = rig.agent_run()
    rig.put_actor(machine_name=OTHER_HOST)
    owner_cancel(rig, node, run_id)
    (cancel,) = rig.cancels(agent_run)
    assert "run_token" in cancel[BODY]  # the token file is on the record's machine
    node.run_once()
    assert rig.record()[TERMINAL_STATE] == "cancelled"


def _context(host: str, config: dict | None = None) -> InvocationContext:
    return InvocationContext("wr-moved", WORK, KIND, host, 1, ACTOR_ID, config or {})


@pytest.mark.parametrize(
    ("reached", "config", "retryable"),
    [
        (False, None, True),
        (True, None, False),
        (True, IDEMPOTENT, True),
    ],
    ids=["never-reached", "may-have-reached", "may-have-reached-idempotent"],
)
def test_a_repeat_on_another_machine_submits_nothing_and_follows_the_unknown_rule(
    rig, reached, config, retryable
) -> None:
    actor = rig.factory(_actor_model(rig))
    rec = rr.write_record(
        rig.store,
        run_id="wr-moved",
        step_id=WORK,
        attempt=1,
        actor=ACTOR_ID,
        machine=HOST,
        socket=str(rig.fake.socket_path),
    )
    rig.store.update_if(rr.AGENT_RUN_RECORDS, rec["id"], {}, {REACHED: reached})
    result = actor.invoke(
        dict(PR), "ek", rig.clock() + timedelta(hours=1), context=_context(OTHER_HOST, config)
    )
    assert result.outcome == FAILED
    assert result.retryable is retryable
    assert result.error.startswith("moved:")
    assert submits(rig) == []
    after = rr.get_record(rig.store, rec["id"])
    assert after["machine"] == HOST
    if reached:  # a run may exist: left open for its own machine's node
        assert after[STATUS] == rr.SUBMITTING
    else:  # no run can exist: closed by the machine that found it
        assert after[TERMINAL_STATE] == ra.NOT_SUBMITTED


def _actor_model(rig) -> Actor:
    return Actor.from_dict(rig.base.get("actors", ACTOR_ID), strict=False)


def test_a_repeat_on_the_records_machine_still_submits(rig) -> None:
    actor = rig.factory(_actor_model(rig))
    result = actor.invoke(dict(PR), "ek", rig.clock() + timedelta(hours=1), context=_context(HOST))
    assert result.outcome == "accepted"
    assert len(rig.book.runs) == 1


def test_a_held_submit_still_lets_the_repeat_send_a_new_deadline(rig, node) -> None:
    book, body = rig.book, fixture("error", "root.limit-reached")

    def handler(method, path, payload):
        if method == POST and path == RUNS:
            return 429, body
        return book(method, path, payload)

    rig.fake.handler = handler
    run_id = rig.start(node)
    record = rig.record()
    assert record["deadline"] is None
    assert record[REACHED] is False
    assert record[LAST_TRY] == ra.HELD_TRY
    rig.fake.handler = book  # the hold is over
    rig.advance(BLOCKED_RETRY_S + 1)
    node.run_once()
    assert rig.work(run_id)[STATUS] == WAITING
    assert rig.work(run_id)[ATTEMPT] == 1
    held, repeat = (p[BODY] for p in submits(rig))
    assert repeat[KEY] == held[KEY]  # the same attempt, the same key
    assert repeat["deadline"] != held["deadline"]  # and a new run deadline
    assert rig.record()["deadline"] == repeat["deadline"]


# -- the version read before the submit: nothing is sent when it fails ----------------------


@pytest.mark.parametrize(
    ("answer", "outcome", "closed"),
    [
        pytest.param((503, fixture("error", "root.unavailable")), BLOCKED, False, id="unavailable"),
        pytest.param((200, ["not", "an", "object"]), FAILED, True, id="outside-the-contract"),
        pytest.param((200, {"api_version": "3.0"}), FAILED, True, id="incompatible"),
    ],
)
def test_a_failed_version_read_sends_no_submit_and_reaches_nothing(
    rig, answer, outcome, closed
) -> None:
    rig.fake.respond("GET /v1/version", *answer)
    actor = rig.factory(_actor_model(rig))
    result = actor.invoke(dict(PR), "ek", rig.clock() + timedelta(hours=1), context=_context(HOST))
    assert result.outcome == outcome
    assert submits(rig) == []
    record = rig.record()
    if closed:
        assert record[TERMINAL_STATE] == ra.NOT_SUBMITTED
        assert result.retryable is False
    else:
        assert record[STATUS] == rr.SUBMITTING
        assert record[REACHED] is False
        assert record["deadline"] is not None  # kept: the attempt ends at it


def test_a_record_with_no_deadline_and_too_little_time_left_is_refused(rig) -> None:
    rr.write_record(
        rig.store, run_id="wr-moved", step_id=WORK, attempt=1, actor=ACTOR_ID, machine=HOST
    )
    actor = rig.factory(_actor_model(rig))
    result = actor.invoke(
        dict(PR), "ek", rig.clock() + timedelta(seconds=30), context=_context(HOST)
    )
    assert result.outcome == FAILED
    assert result.retryable is False
    assert submits(rig) == []
