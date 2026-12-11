"""What the run-agent actor answers once a submit of an attempt may have reached the core.

From the review of 0.50.0, each test end to end through ``RunAgentActor.invoke``, the engine
and the node's hooks against a fake core on a Unix socket:

* a store error after a send (noting the try, reading the record on a repeat, the conflict
  branch, closing a refused record) is answered ``blocked``: the same attempt asks again with
  the same key, so a step that is not idempotent never makes a second run;
* a submit answered ``internal``, or with a typed code the contract does not list, after it
  was sent is a lost answer, not a refusal;
* a final refusal after an earlier try may have reached the core closes the record
  ``abandoned`` (a run may exist), never ``not_submitted``;
* ``submit_may_have_reached`` of a record with no flag (written by 0.49) counts as reached
  unless no send happened, and once true it is never written false.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest

from culture_rules.actors import run_agent as ra
from culture_rules.actors import run_agent_hooks as hooks
from culture_rules.actors import run_records as rr
from culture_rules.engine.actorport import BLOCKED, FAILED, InvocationContext
from culture_rules.engine.runs import BLOCKED_RETRY_MAX_S, BLOCKED_RETRY_S
from culture_rules.model.actor import Actor
from culture_rules.model.common import RetryPolicy
from culture_rules.store.port import StoreError
from tests.actors.agents_contract import fixture
from tests.actors.run_agent_rig import ACTOR_ID, HOST, KIND, OTHER_HOST, PR, WORK, Rig

STATUS, WAITING, FAILED_STATUS = "status", "waiting", "failed"
AGENT_RUN_ID, ATTEMPT, BODY = "agent_run_id", "attempt", "body"
TERMINAL_STATE, MESSAGE = "terminal_state", "message"
REACHED, LAST_TRY, DEADLINE = "submit_may_have_reached", "submit_last_try", "deadline"
RUNS, POST = "/v1/runs", "POST"
ERROR, UPDATE_IF, ACTORS, CHECKOUTS = "error", "update_if", "actors", "checkouts"
DENIED = "root.denied"
RETRY = RetryPolicy(max_attempts=3, backoff_s=0.0)
LOST = [0.5] * 3  # the submit takes effect; every keyed try of one invoke loses its answer
MAY_EXIST = "a run may exist"


@pytest.fixture
def rig():
    built = Rig()
    try:
        yield built
    finally:
        built.close()


class FlakyStore:
    """The rig's store, with chosen calls failing as a store with no primary does.

    ``fails(name, args)`` is asked before each call of the records collection; a true answer
    raises :class:`StoreError` instead of making the call. ``after(name, args)`` runs after a
    call that was made (a test uses it to stand in for another process writing meanwhile).
    """

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.fails: Callable[[str, tuple], bool] = lambda _name, _args: False
        self.after: Callable[[str, tuple], None] = lambda _name, _args: None

    def __getattr__(self, name: str) -> Any:
        target = getattr(self._inner, name)
        if not callable(target):
            return target

        def call(*args: Any, **kwargs: Any) -> Any:
            ours = bool(args) and args[0] == rr.AGENT_RUN_RECORDS
            if ours and self.fails(name, args):
                raise StoreError("no primary: the call was not made")
            answer = target(*args, **kwargs)
            if ours:
                self.after(name, args)
            return answer

        return call


def fail_once(flaky: FlakyStore, match: Callable[[str, tuple], bool]) -> list[int]:
    """Make the first call ``match`` accepts fail; answer the list of failures made."""
    made: list[int] = []

    def fails(name: str, args: tuple) -> bool:
        if not made and match(name, args):
            made.append(1)
            return True
        return False

    flaky.fails = fails
    return made


def flaky_node(rig, host: str = HOST) -> tuple[Any, FlakyStore]:
    """A node whose run-agent actors write their records through a :class:`FlakyStore`."""
    flaky = FlakyStore(rig.store)

    def factory(actor: Actor) -> ra.RunAgentActor:
        adapter = ra.RunAgentActor(
            flaky,
            agent_id=actor.params["agent_id"],
            harness=actor.params["harness"],
            checkouts=actor.params["checkouts"],
            caller=actor.params["caller"],
            actor_id=actor.id,
            client=rig.client(),
            tokens=rig.tokens,
            clock=rig.clock,
        )
        rig.adapters.append(adapter)
        return adapter

    return rig.node(host, adapters={"agent": factory}), flaky


def answer_once(rig, status: int, body: Any) -> None:
    """The core acts on the next submit (it may make the run), then answers ``status, body``."""
    book, left = rig.book, {"n": 1}

    def handler(method, path, payload):
        real = book(method, path, payload)
        if method == POST and path == RUNS and left["n"] > 0:
            left["n"] -= 1
            return status, body
        return real

    rig.fake.handler = handler


def refuse_later_submits(rig, status: int, body: Any) -> None:
    """Every submit from now on is refused with ``status, body`` and takes no effect."""
    book = rig.book

    def handler(method, path, payload):
        if method == POST and path == RUNS:
            return status, body
        return book(method, path, payload)

    rig.fake.handler = handler


def ask_again(rig, node, times: int = 1) -> None:
    for _ in range(times):
        rig.advance(BLOCKED_RETRY_MAX_S + 1)
        node.run_once()


def keys_sent(rig) -> set[str]:
    return {p[BODY]["idempotency_key"] for p in rig.fake.seen(POST, RUNS)}


def assert_one_run_waiting(rig, run_id: str) -> None:
    assert len(rig.book.runs) == 1
    assert len(keys_sent(rig)) == 1  # every try of the step carried the same key
    work = rig.work(run_id)
    assert work[ATTEMPT] == 1
    assert work[STATUS] == WAITING
    assert rig.record()[AGENT_RUN_ID] == rig.agent_run()


# -- decision 1: a store error after a send never raises ------------------------------------


def _notes_a_try(name: str, args: tuple) -> bool:
    return name == UPDATE_IF and LAST_TRY in args[3]


def test_a_store_error_noting_a_lost_answer_starts_no_second_run(rig) -> None:
    node, flaky = flaky_node(rig)
    made = fail_once(flaky, _notes_a_try)
    rig.fake.post_stalls = list(LOST)
    run_id = rig.start(node, retry=RETRY)  # not idempotent
    assert made == [1]
    assert rig.work(run_id)[STATUS] == BLOCKED
    ask_again(rig, node)
    assert_one_run_waiting(rig, run_id)


def test_a_store_error_reading_the_record_on_a_repeat_is_blocked(rig) -> None:
    node, flaky = flaky_node(rig)
    rig.fake.post_stalls = list(LOST)
    run_id = rig.start(node, retry=RETRY)
    assert rig.work(run_id)[STATUS] == BLOCKED
    made = fail_once(flaky, lambda name, _args: name == "get")
    ask_again(rig, node)
    assert made == [1]
    assert rig.work(run_id)[STATUS] == BLOCKED
    assert rig.work(run_id)[ATTEMPT] == 1
    ask_again(rig, node)
    assert_one_run_waiting(rig, run_id)


def test_a_store_error_in_the_conflict_branch_is_blocked_and_the_run_stays_tracked(
    rig, monkeypatch
) -> None:
    node = rig.node()
    rig.fake.post_stalls = list(LOST)
    run_id = rig.start(node, retry=RETRY)
    (agent_run,) = rig.book.runs
    rig.advance(5)  # a later write: the node's router rebuilds the actor from it
    doc = rig.base.get(ACTORS, ACTOR_ID)  # the repeat sends another request: a conflict
    doc["params"][CHECKOUTS] = {next(iter(doc["params"][CHECKOUTS])): "/srv/repos/other"}
    doc["updated_at"] = "2026-12-11T00:00:00Z"
    rig.base.put(ACTORS, doc)
    real, made = rr.set_agent_run_id, []

    def fails_once(*args, **kwargs):
        if not made:
            made.append(1)
            raise StoreError("no primary: the write was not made")
        return real(*args, **kwargs)

    monkeypatch.setattr(rr, "set_agent_run_id", fails_once)
    ask_again(rig, node)
    assert made == [1]
    assert rig.work(run_id)[STATUS] == BLOCKED
    assert rig.work(run_id)[ATTEMPT] == 1
    ask_again(rig, node, times=3)
    work = rig.work(run_id)
    assert work[STATUS] == FAILED_STATUS
    assert "conflict" in work[ERROR][MESSAGE]
    assert len(rig.book.runs) == 1
    assert rig.record()[AGENT_RUN_ID] == agent_run
    assert len(rig.cancels(agent_run)) == 1


def test_a_store_error_closing_a_refused_submit_is_blocked_not_raised(rig) -> None:
    node, flaky = flaky_node(rig)
    refuse_later_submits(rig, 403, fixture(ERROR, DENIED))
    made = fail_once(
        flaky, lambda name, args: name == UPDATE_IF and args[3].get(STATUS) == rr.TERMINAL
    )
    run_id = rig.start(node, retry=RETRY)
    assert made == [1]
    assert rig.work(run_id)[STATUS] == BLOCKED
    ask_again(rig, node)
    work = rig.work(run_id)
    assert work[STATUS] == FAILED_STATUS
    assert work[ATTEMPT] == 1
    assert work[ERROR][MESSAGE].startswith("denied:")
    assert rig.record()[STATUS] == rr.TERMINAL


def test_a_store_error_before_any_send_is_still_raised(rig) -> None:
    flaky = FlakyStore(rig.store)
    flaky.fails = lambda name, _args: name == "insert"
    actor = ra.RunAgentActor(
        flaky,
        agent_id="thor-culture-agents",
        harness="claude-code",
        checkouts={PR["repo"]: "/srv/repos/demo"},
        caller="thor-rules",
        actor_id=ACTOR_ID,
        client=rig.client(),
        tokens=rig.tokens,
        clock=rig.clock,
    )
    context = InvocationContext("wr-first", WORK, KIND, HOST, 1, ACTOR_ID, {})
    request, deadline = dict(PR), rig.clock() + timedelta(hours=1)
    with pytest.raises(StoreError):
        actor.invoke(request, "ek", deadline, context=context)
    assert rig.fake.seen(POST, RUNS) == []


# -- decision 2: internal or an unlisted code after the send; final refusals -----------------

AFTER_SEND = [
    pytest.param(
        500,
        {ERROR: {"code": "internal", MESSAGE: "durable but unreadable"}},
        ra.INTERNAL_TRY,
        id="internal",
    ),
    pytest.param(
        500,
        {ERROR: {"code": "boom", MESSAGE: "not a contract code"}},
        ra.OUTSIDE_CONTRACT_TRY,
        id="unlisted-code",
    ),
]


@pytest.mark.parametrize(("http_status", "body", "kind"), AFTER_SEND)
def test_an_internal_or_unlisted_answer_after_the_send_is_a_lost_answer(
    rig, http_status, body, kind
) -> None:
    answer_once(rig, http_status, body)
    node = rig.node()
    run_id = rig.start(node, retry=RETRY)
    assert len(rig.book.runs) == 1  # the core made the run before it answered
    assert rig.work(run_id)[STATUS] == BLOCKED
    record = rig.record()
    assert record[STATUS] == rr.SUBMITTING
    assert record[REACHED] is True
    assert record[LAST_TRY] == kind
    ask_again(rig, node)
    assert_one_run_waiting(rig, run_id)
    assert rig.cancels(rig.agent_run()) == []


def test_internal_at_the_version_read_still_fails_the_step(rig) -> None:
    rig.fake.respond("GET /v1/version", 500, fixture(ERROR, "root.internal"))
    node = rig.node()
    run_id = rig.start(node, retry=RETRY)
    assert rig.work(run_id)[STATUS] == FAILED_STATUS
    assert rig.fake.seen(POST, RUNS) == []
    assert rig.record()[TERMINAL_STATE] == ra.NOT_SUBMITTED


FINAL = [
    pytest.param(403, DENIED, id="denied"),
    pytest.param(400, "root.invalid-with-field", id="invalid"),
    pytest.param(400, "root.unsupported", id="unsupported"),
]


@pytest.mark.parametrize(("http_status", "name"), FINAL)
def test_a_final_refusal_after_a_try_may_have_reached_closes_the_record_abandoned(
    rig, http_status, name
) -> None:
    node = rig.node()
    rig.fake.post_stalls = list(LOST)
    run_id = rig.start(node, retry=RETRY)
    assert len(rig.book.runs) == 1
    refuse_later_submits(rig, http_status, fixture(ERROR, name))
    ask_again(rig, node)
    work = rig.work(run_id)
    assert work[STATUS] == FAILED_STATUS
    assert work[ATTEMPT] == 1
    assert MAY_EXIST in work[ERROR][MESSAGE]
    assert "its own deadline" in work[ERROR][MESSAGE]
    record = rig.record()
    assert record[STATUS] == rr.TERMINAL
    assert record[TERMINAL_STATE] == ra.ABANDONED
    assert len(rig.book.runs) == 1


def test_a_final_refusal_when_no_try_reached_still_closes_not_submitted(rig) -> None:
    node = rig.node()
    refuse_later_submits(rig, 403, fixture(ERROR, DENIED))
    run_id = rig.start(node, retry=RETRY)
    work = rig.work(run_id)
    assert work[STATUS] == FAILED_STATUS
    assert MAY_EXIST not in work[ERROR][MESSAGE]
    assert rig.record()[TERMINAL_STATE] == ra.NOT_SUBMITTED


# -- decisions 3 and 4: a moved attempt, and the token sweep -------------------------------


def _stale_token_file(rig) -> Any:
    import os
    import time

    rig.tokens.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    stale = rig.tokens.directory / "thor-culture-agents.run.stale"
    stale.write_text("x")
    old = time.time() - 2 * hooks.TOKEN_SWEEP_GRACE_S
    os.utime(stale, (old, old))
    return stale


def test_a_moved_attempt_that_never_reached_is_closed_not_submitted_at_once(rig) -> None:
    node = rig.node()
    rig.fake.stop()  # no try of attempt 1 can reach the core
    run_id = rig.start(node, retry=RETRY)
    rig.put_actor(machine_name=OTHER_HOST)  # the old machine is retired: its node never runs
    rig.fake.start()
    elsewhere = rig.node(OTHER_HOST)
    rig.advance(BLOCKED_RETRY_S + 1)
    elsewhere.run_once()
    first = {r[ATTEMPT]: r for r in rig.records()}[1]
    assert first[STATUS] == rr.TERMINAL
    assert first[TERMINAL_STATE] == ra.NOT_SUBMITTED
    assert rig.work(run_id)[ATTEMPT] == 2
    stale = _stale_token_file(rig)
    rig.book.finish(rig.agent_run(), "succeeded", commits=[])
    elsewhere.run_once()
    elsewhere.run_once()
    assert rig.work(run_id)[STATUS] == "succeeded"
    assert not stale.exists()  # the new machine's node swept it: no record holds it back


def test_another_machines_open_record_with_no_run_id_does_not_hold_the_sweep(rig) -> None:
    node = rig.node()
    rig.fake.post_stalls = list(LOST)  # attempt 1 may have reached the core: it stays open
    rig.start(node, retry=RETRY)
    rig.put_actor(machine_name=OTHER_HOST)
    elsewhere = rig.node(OTHER_HOST)
    rig.advance(BLOCKED_RETRY_S + 1)
    elsewhere.run_once()
    first = {r[ATTEMPT]: r for r in rig.records()}[1]
    assert first["machine"] == HOST
    assert first[STATUS] == rr.SUBMITTING  # left for its own machine's node
    stale = _stale_token_file(rig)
    assert hooks.sweep_token_files(rig.base, [rig.tokens], HOST) == 0  # its own machine waits
    assert stale.exists()
    assert hooks.sweep_token_files(rig.base, [rig.tokens], OTHER_HOST) == 1
    assert not stale.exists()


# -- decision 6: the flag of a record from 0.49, and once true always true -----------------


def _moved_repeat(rig, changes: dict[str, Any]) -> Any:
    actor = rig.factory(Actor.from_dict(rig.base.get(ACTORS, ACTOR_ID), strict=False))
    rec = rr.write_record(
        rig.store, run_id="wr-old", step_id=WORK, attempt=1, actor=ACTOR_ID, machine=HOST
    )
    rig.base.update_if(rr.AGENT_RUN_RECORDS, rec["id"], {}, changes)
    context = InvocationContext("wr-old", WORK, KIND, OTHER_HOST, 1, ACTOR_ID, {})
    return actor.invoke(dict(PR), "ek", rig.clock() + timedelta(hours=1), context=context)


def test_a_049_record_whose_deadline_was_cleared_after_a_send_counts_as_reached(rig) -> None:
    # 0.49 wrote step_key and the deadline before each send and cleared the deadline on a
    # limit_reached answer, even after an earlier try's answer was lost
    result = _moved_repeat(rig, {"step_key": "ek", DEADLINE: None, "socket": None})
    assert result.outcome == FAILED
    assert result.retryable is False  # a run may exist: not retried unless idempotent
    assert rig.record()[STATUS] == rr.SUBMITTING


def test_a_record_with_no_flag_and_no_send_counts_as_never_reached(rig) -> None:
    result = _moved_repeat(rig, {})
    assert result.outcome == FAILED
    assert result.retryable is True
    assert rig.record()[TERMINAL_STATE] == ra.NOT_SUBMITTED


@pytest.mark.parametrize("held", [False, True], ids=["unreachable", "held"])
def test_a_flag_set_true_meanwhile_is_never_written_back_false(rig, held) -> None:
    node, flaky = flaky_node(rig)

    def another_process_noted_a_reached_try(name: str, args: tuple) -> None:
        if name == UPDATE_IF and "step_key" in args[3]:
            rig.base.update_if(rr.AGENT_RUN_RECORDS, args[1], {}, {REACHED: True})

    flaky.after = another_process_noted_a_reached_try
    if held:
        refuse_later_submits(rig, 429, fixture(ERROR, "root.limit-reached"))
    else:
        rig.fake.stop()
    rig.start(node, retry=RETRY)
    record = rig.record()
    assert record[REACHED] is True
    assert record[DEADLINE] is not None  # a try may have reached: the first deadline stays
