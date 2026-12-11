"""t12: restarts and outages around the agent actor's node hooks (h3, h30, h23, c31).

"Stopping the node" is a node object that dies (a ``BaseException`` out of its cycle) and a
new node over the same store and the same fake core; "the core restarted" is the fake core's
``stop()`` and ``start()`` (its runs survive, as on disk); "the store unreachable" is the
node's view of the store raising on every call. Each ends with the step finished once with
the run's real state. The table of c31 is run end to end through the actor and the hooks,
the fake core answering the contract's own error bodies.
"""

from __future__ import annotations

import pytest

from culture_rules.actors import run_agent as ra
from culture_rules.actors import run_records as rr
from culture_rules.engine.actorport import BLOCKED
from culture_rules.model.common import RetryPolicy
from culture_rules.store.port import StoreError
from tests.actors.agents_contract import fixture
from tests.actors.run_agent_rig import COMMIT, Rig
from tests.engine.run_helpers import Crash

STATUS, STATE, WAITING = "status", "state", "waiting"
SUCCEEDED, FAILED = "succeeded", "failed"
ERROR, MESSAGE, ATTEMPT = "error", "message", "attempt"
RUNS_ROUTE = "/v1/runs"
SUBMIT, TERMINAL_STATE = "submit", "terminal_state"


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


def finish_and_check(rig, node, run_id: str, state: str = SUCCEEDED) -> None:
    """End the run at the core, cycle twice, and find the step finished once with it."""
    rig.book.finish(rig.agent_run(), state, commits=[COMMIT])
    node.run_once()
    node.run_once()
    assert rig.deliveries(run_id) == 1
    work = rig.work(run_id)
    assert work[STATUS] == (SUCCEEDED if state == SUCCEEDED else FAILED)
    assert rig.record()[TERMINAL_STATE] == state


# -- the node stops (h3) -------------------------------------------------------------------


def test_the_node_stops_between_the_record_and_the_submit(rig, node, monkeypatch) -> None:
    real = ra.BoundedControlClient.submit

    def dies(_self, *_args, **_kwargs):
        raise Crash("the node stopped before the submit")

    monkeypatch.setattr(ra.BoundedControlClient, SUBMIT, dies)
    run_id = rig.begin(node)
    with pytest.raises(Crash):
        node.run_once()
    assert rig.record()[STATUS] == rr.SUBMITTING
    assert rig.book.runs == {}
    monkeypatch.setattr(ra.BoundedControlClient, SUBMIT, real)
    rig.lease_lapses()
    restarted = rig.node()
    restarted.run_once()
    assert len(rig.book.runs) == 1
    assert rig.work(run_id)[STATUS] == WAITING
    assert rig.work(run_id)[ATTEMPT] == 1
    finish_and_check(rig, restarted, run_id)


def test_the_node_stops_between_the_submit_and_its_answer(rig, node, monkeypatch) -> None:
    real = ra.BoundedControlClient.submit

    def answers_then_dies(self, *args, **kwargs):
        real(self, *args, **kwargs)  # the core created the run
        raise Crash("the node stopped before it read the answer")

    monkeypatch.setattr(ra.BoundedControlClient, SUBMIT, answers_then_dies)
    run_id = rig.begin(node)
    with pytest.raises(Crash):
        node.run_once()
    assert len(rig.book.runs) == 1
    assert rig.record()["agent_run_id"] is None
    monkeypatch.setattr(ra.BoundedControlClient, SUBMIT, real)
    rig.lease_lapses()
    restarted = rig.node()
    restarted.run_once()  # the same attempt replays the key and finds the same run
    assert len(rig.book.runs) == 1
    assert rig.record()["agent_run_id"] == rig.agent_run()
    assert rig.tokens.read(rig.agent_run()) is None  # a replay carries no token
    finish_and_check(rig, restarted, run_id, state=FAILED)


def test_the_node_stops_while_the_step_waits(rig, node) -> None:
    run_id = rig.start(node)
    del node  # the node is gone; its run and its record are not
    restarted = rig.node()
    finish_and_check(rig, restarted, run_id)


def test_the_core_restarts_while_the_step_waits(rig, node) -> None:
    run_id = rig.start(node)
    rig.fake.stop()
    rig.advance(120)
    node.run_once()
    node.run_once()
    assert rig.work(run_id)[STATUS] == WAITING
    assert rig.record()[STATUS] == rr.SUBMITTED
    rig.fake.start()
    finish_and_check(rig, node, run_id)


def test_the_core_ends_the_run_while_it_is_down(rig, node) -> None:
    run_id = rig.start(node)
    rig.fake.stop()
    rig.book.finish(rig.agent_run(), "timed_out", commits=[COMMIT])
    node.run_once()
    assert rig.work(run_id)[STATUS] == WAITING
    rig.fake.start()
    node.run_once()
    node.run_once()
    assert rig.deliveries(run_id) == 1
    work = rig.work(run_id)
    assert work[STATUS] == FAILED
    assert COMMIT in work[ERROR][MESSAGE]


# -- the store does not answer (h30) -------------------------------------------------------


def test_the_store_unreachable_while_the_step_waits_then_back(rig, node) -> None:
    run_id = rig.start(node)
    agent_run = rig.agent_run()
    rig.store.down = True
    rig.book.finish(agent_run, SUCCEEDED, commits=[COMMIT])
    report = node.run_once()  # nothing crashes; every stage records its failure
    assert report.errors
    node.run_once()
    rig.store.down = False
    assert rig.work(run_id)[STATUS] == WAITING  # no state was invented meanwhile
    assert rig.record()[STATUS] == rr.SUBMITTED
    node.run_once()
    node.run_once()
    assert rig.deliveries(run_id) == 1
    assert rig.work(run_id)[STATUS] == SUCCEEDED
    assert rig.record()[TERMINAL_STATE] == SUCCEEDED


def test_the_store_lost_between_the_delivery_and_the_record(rig, node, monkeypatch) -> None:
    run_id = rig.start(node)
    rig.book.finish(rig.agent_run(), SUCCEEDED, commits=[COMMIT])
    real = rr.mark_terminal

    def lost(*_args, **_kwargs):
        raise StoreError("no primary: the write was not made")

    monkeypatch.setattr(rr, "mark_terminal", lost)
    node.run_once()
    assert rig.work(run_id)[STATUS] == SUCCEEDED  # delivered before the record was settled
    assert rig.record()[STATUS] == rr.SUBMITTED
    monkeypatch.setattr(rr, "mark_terminal", real)
    node.run_once()
    assert rig.deliveries(run_id) == 1
    assert rig.record()[TERMINAL_STATE] == SUCCEEDED


# -- while a step waits (c31, h23) ---------------------------------------------------------


def test_a_core_that_does_not_answer_changes_nothing_before_the_deadline(rig, node) -> None:
    run_id = rig.start(node, timeout_s=3600)
    rig.fake.stop()
    for _ in range(5):
        rig.advance(600)  # 3000 s: still inside the step's deadline
        node.run_once()
    assert rig.work(run_id)[STATUS] == WAITING
    assert rig.record()[STATUS] == rr.SUBMITTED
    assert rig.deliveries(run_id) == 0


def test_an_unavailable_answer_while_waiting_changes_nothing(rig, node) -> None:
    run_id = rig.start(node)
    book = rig.book
    unavailable = fixture(ERROR, "root.unavailable")

    def handler(method, path, body):
        if method == "GET" and path.startswith(RUNS_ROUTE + "/"):
            return 503, unavailable
        return book(method, path, body)

    rig.fake.handler = handler
    node.run_once()
    node.run_once()
    assert rig.work(run_id)[STATUS] == WAITING
    rig.fake.handler = book
    finish_and_check(rig, node, run_id)


def test_a_run_the_core_no_longer_knows_fails_the_step(rig, node) -> None:
    run_id = rig.start(node, retry=RetryPolicy(max_attempts=3, backoff_s=0.0))
    rig.book.runs.pop(rig.agent_run())  # its directory was removed after 30 days
    node.run_once()
    node.run_once()
    work = rig.work(run_id)
    assert work[STATUS] == FAILED
    assert work[ATTEMPT] == 1
    assert "not_found" in work[ERROR][MESSAGE]
    assert rig.deliveries(run_id) == 1


# -- at submit (c31, h23) ------------------------------------------------------------------


def refuse_submits(rig, name: str, status: int) -> None:
    book, body = rig.book, fixture(ERROR, name)

    def handler(method, path, payload):
        if method == "POST" and path == RUNS_ROUTE:
            return status, body
        return book(method, path, payload)

    rig.fake.handler = handler


@pytest.mark.parametrize(
    ("name", "http_status"),
    [("root.limit-reached", 429), ("root.unavailable", 503)],
)
def test_a_held_submit_leaves_the_step_blocked_without_an_attempt(rig, node, name, http_status):
    refuse_submits(rig, name, http_status)
    run_id = rig.start(node, retry=RetryPolicy(max_attempts=3, backoff_s=0.0))
    work = rig.work(run_id)
    assert work[STATUS] == BLOCKED
    assert work[ATTEMPT] == 1
    assert rig.book.runs == {}


def test_a_core_that_does_not_answer_the_submit_leaves_the_step_blocked(rig, node) -> None:
    rig.fake.stop()
    run_id = rig.start(node)
    work = rig.work(run_id)
    assert work[STATUS] == BLOCKED
    assert work[ATTEMPT] == 1
    rig.fake.start()
    rig.advance(120)
    node.run_once()
    assert rig.work(run_id)[STATUS] == WAITING
    assert len(rig.book.runs) == 1


@pytest.mark.parametrize(
    ("name", "http_status", "code"),
    [
        ("root.denied", 403, "denied"),
        ("root.invalid-with-field", 400, "invalid"),
        ("root.unsupported", 400, "unsupported"),
        ("root.not-found", 404, "not_found"),
        ("root.incompatible-version", 409, "incompatible_version"),
    ],
)
def test_a_refused_submit_fails_the_step_not_retried(rig, node, name, http_status, code) -> None:
    refuse_submits(rig, name, http_status)
    run_id = rig.start(node, retry=RetryPolicy(max_attempts=3, backoff_s=0.0))
    node.run_once()
    work = rig.work(run_id)
    assert work[STATUS] == FAILED
    assert work[ATTEMPT] == 1
    assert code in work[ERROR][MESSAGE]
    assert rig.record()[TERMINAL_STATE] == ra.NOT_SUBMITTED


def test_an_unavailable_answer_to_a_cancel_is_a_try_and_the_cancel_is_asked_again(
    rig, node
) -> None:
    from culture_rules.actors import run_agent_hooks as hooks_mod
    from culture_rules.engine.runs import Containment

    run_id = rig.start(node)
    agent_run = rig.agent_run()
    book = rig.book
    unavailable = fixture(ERROR, "root.unavailable")
    refuse = {"on": True}

    def handler(method, path, body):
        if refuse["on"] and method == "POST" and path.endswith("/cancel"):
            return 503, unavailable
        return book(method, path, body)

    rig.fake.handler = handler
    Containment(rig.base, clock=rig.clock).cancel(run_id, "ops")
    node.run_once()
    record = rig.record()
    assert not record.get("cancel_refused")  # "try again shortly" is not a refusal for good
    assert not record.get("cancel_sent_at")
    assert 1 <= record["cancel_attempts"] < hooks_mod.CANCEL_ATTEMPTS
    refuse["on"] = False
    node.run_once()
    assert rig.record().get("cancel_sent_at")
    assert rig.cancels(agent_run) != []
