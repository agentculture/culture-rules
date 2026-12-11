"""Regression tests for what the review of the run-agent actor found.

Each test names the failure it guards: a second run after a store error, a blocked step's
record closed too early, a run's reads and cancel sent to an edited socket, an outage before
any submit (which keeps the attempt's first deadline since 0.50.0), an unreadable token file,
a result whose commits are not commit ids, one bad actor document stopping the node's stages,
and a slow core holding a node cycle.
"""

from __future__ import annotations

import pytest

from culture_rules.actors import run_agent as ra
from culture_rules.actors import run_agent_hooks as hooks
from culture_rules.actors import run_mapping as rm
from culture_rules.actors import run_records as rr
from culture_rules.model.common import RetryPolicy
from culture_rules.node.actors import ActorRefused
from culture_rules.store.memory import MemoryStore
from culture_rules.store.port import StoreError
from tests.actors.run_agent_rig import ACTOR_ID, COMMIT, HOST, Rig

STATUS, WAITING, SUCCEEDED = "status", "waiting", "succeeded"
AGENT_RUN_ID, ATTEMPT = "agent_run_id", "attempt"
BAD_ACTOR = "bad-actor"


@pytest.fixture
def rig():
    built = Rig()
    try:
        yield built
    finally:
        built.close()


def finish(rig, node, run_id: str) -> None:
    rig.book.finish(rig.agent_run(), SUCCEEDED, commits=[COMMIT])
    node.run_once()
    node.run_once()
    assert rig.deliveries(run_id) == 1
    assert rig.work(run_id)[STATUS] == SUCCEEDED


# -- a store error after the core accepted the run ----------------------------------------


def test_a_store_error_after_acceptance_starts_no_second_run(rig, monkeypatch) -> None:
    node = rig.node()
    real = rr.set_agent_run_id
    calls = []

    def fails_once(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise StoreError("no primary: the write was not made")
        return real(*args, **kwargs)

    monkeypatch.setattr(rr, "set_agent_run_id", fails_once)
    run_id = rig.start(node, retry=RetryPolicy(max_attempts=3, backoff_s=1.0))
    assert len(rig.book.runs) == 1
    assert rig.record()[AGENT_RUN_ID] is None
    for _ in range(4):  # the step asks again as the same attempt, with the same key
        rig.advance(30)
        node.run_once()
    assert len(rig.book.runs) == 1
    assert rig.work(run_id)[ATTEMPT] == 1
    assert rig.record()[AGENT_RUN_ID] == rig.agent_run()
    finish(rig, node, run_id)


# -- a blocked step's record is still live ------------------------------------------------


def test_a_blocked_steps_record_is_not_closed_and_the_repeat_submits_once(rig) -> None:
    node = rig.node()
    rig.fake.stop()
    run_id = rig.start(node)
    node.run_once()  # the cancel hook sees the blocked step: its record stays open
    assert rig.work(run_id)[STATUS] in ("blocked", "pending")
    assert rig.record()[STATUS] == rr.SUBMITTING
    assert rig.record()["terminal_state"] is None
    rig.fake.start()
    for _ in range(4):
        rig.advance(30)
        node.run_once()
    assert len(rig.book.runs) == 1
    assert rig.work(run_id)[ATTEMPT] == 1
    assert rig.record()[STATUS] == rr.SUBMITTED
    finish(rig, node, run_id)


def test_a_record_that_gets_its_run_id_after_being_closed_is_open_again() -> None:
    store = MemoryStore()
    rec = rr.write_record(store, run_id="r", step_id="s", attempt=1, actor="a", machine=HOST)
    rr.mark_terminal(store, rec["id"], hooks.ABANDONED)
    got = rr.set_agent_run_id(store, rec["id"], "run_1")
    assert got[STATUS] == rr.SUBMITTED
    assert got["terminal_state"] is None
    assert got["terminal_at"] is None


# -- the socket that accepted the run -----------------------------------------------------


def test_a_runs_reads_and_cancel_go_to_the_socket_its_submit_went_to(rig) -> None:
    node = rig.node()
    rig.start(node)
    actor = rig.adapters[-1]
    record = rig.record()
    assert record["socket"] == str(rig.fake.socket_path)
    assert actor.client_for(record) is actor.client
    moved = ra.RunAgentActor(
        rig.store,
        agent_id=actor.agent_id,
        harness=actor.harness,
        checkouts=actor.checkouts,
        caller="thor-rules",
        socket_path=str(rig.socket_dir / "other.sock"),  # the document was edited
        tokens=rig.tokens,
    )
    assert moved.client_for(record).path == str(rig.fake.socket_path)
    assert moved.cancel_run(record) == ra.SENT  # the token went to the run's own core
    assert len(rig.cancels(rig.agent_run())) == 1


# -- an outage before any submit was sent -------------------------------------------------


def test_an_outage_before_the_submit_keeps_the_first_deadline_and_reached_nothing(rig) -> None:
    node = rig.node()
    rig.fake.stop()
    rig.start(node)
    assert rig.book.runs == {}
    record = rig.record()
    # the attempt keeps its first deadline (it ends when that passes, then a new attempt
    # submits) and the record says no try reached the core, so that end is retryable
    assert record["deadline"] is not None
    assert record["submit_may_have_reached"] is False
    assert record["submit_last_try"] == "unreachable"


# -- an unreadable token file -------------------------------------------------------------


@pytest.mark.parametrize(
    "error", [PermissionError("denied"), UnicodeDecodeError("utf-8", b"", 0, 1, "x")]
)
def test_a_token_file_that_cannot_be_read_cancels_as_the_sockets_owner(
    rig, monkeypatch, error
) -> None:
    node = rig.node()
    rig.start(node)

    def unreadable(_run_id):
        raise error

    monkeypatch.setattr(rig.tokens, "read", unreadable)
    outcome = ra.cancel_record(rig.client(), rig.tokens, rig.record())
    assert outcome == ra.SENT_WITHOUT_TOKEN
    (sent,) = rig.cancels(rig.agent_run())
    assert sent["body"]["without_token"] is True


# -- a result whose commits are not commit ids --------------------------------------------


@pytest.mark.parametrize("commits", ["abc", {"a": 1}, 5, [1], [""]])
def test_commits_that_are_not_a_list_of_commit_ids_are_not_passed_on(commits) -> None:
    body = {"run_id": "run_1", "state": SUCCEEDED, "commits": commits}
    with pytest.raises(ValueError, match="commits"):
        rm.map_run_result(body)


def test_no_commits_is_an_empty_list() -> None:
    result = rm.map_run_result({"run_id": "run_1", "state": SUCCEEDED, "commits": None})
    assert result.output["commits"] == []


# -- one actor document the factory refuses -----------------------------------------------


def test_a_refused_actor_document_does_not_stop_the_other_actors_records(rig) -> None:
    def factory(actor):
        if actor.id == BAD_ACTOR:
            raise ActorRefused("run_agent_format", "params.agent_id: not a mesh id")
        return rig.factory(actor)

    rig.put_actor(actor_id=BAD_ACTOR)
    # the refused actor's record is the oldest, so both hooks meet it first
    rr.write_record(rig.base, run_id="gone", step_id="s", attempt=1, actor=BAD_ACTOR, machine=HOST)
    node = rig.node(adapters={"agent": factory})
    run_id = rig.start(node)
    assert not [e for e in node.errors if isinstance(e, ActorRefused)]
    rig.book.finish(rig.agent_run(), SUCCEEDED, commits=[COMMIT])
    node.run_once()
    node.run_once()
    assert not [e for e in node.errors if isinstance(e, ActorRefused)]
    assert rig.work(run_id)[STATUS] == SUCCEEDED
    assert ACTOR_ID in {r["actor"] for r in rig.records() if r[STATUS] == rr.TERMINAL}


# -- a slow core does not hold a node cycle -----------------------------------------------


def test_a_stage_stops_at_its_budget_and_goes_on_from_there_next_cycle(monkeypatch) -> None:
    ticks = iter(range(1000))
    monkeypatch.setattr(hooks.time, "monotonic", lambda: float(next(ticks)))
    records = [{"id": name} for name in ("a", "b", "c")]
    hooks._stopped_at.clear()
    first = [r["id"] for r in hooks._in_turn("deliver", HOST, records, 1.5)]
    second = [r["id"] for r in hooks._in_turn("deliver", HOST, records, 1.5)]
    third = [r["id"] for r in hooks._in_turn("deliver", HOST, records, 1.5)]
    assert (first, second, third) == (["a"], ["b"], ["c"])
    everything = [r["id"] for r in hooks._in_turn("deliver", HOST, records, 100.0)]
    assert sorted(everything) == ["a", "b", "c"]
    assert hooks._stopped_at == {}


# -- the open records are asked for by status ---------------------------------------------


class IndexedStore(MemoryStore):
    def __init__(self) -> None:
        super().__init__()
        self.indexes: list[tuple] = []
        self.wheres: list[dict] = []

    def ensure_index(self, collection, keys, *, name, **_options) -> None:
        self.indexes.append((collection, tuple(keys), name))

    def find(self, collection, where=None, **kw):
        self.wheres.append(dict(where or {}))
        return super().find(collection, where, **kw)


def test_open_records_are_read_by_status_with_one_index() -> None:
    store = IndexedStore()
    done = rr.write_record(store, run_id="r", step_id="s", attempt=1, actor="a", machine=HOST)
    rr.mark_terminal(store, done["id"], SUCCEEDED)
    live = rr.write_record(store, run_id="r", step_id="s", attempt=2, actor="a", machine=HOST)
    store.wheres.clear()
    assert [r["id"] for r in rr.list_open(store, HOST)] == [live["id"]]
    rr.list_open(store, HOST)
    assert all("status" in where for where in store.wheres)
    assert store.indexes == [(rr.AGENT_RUN_RECORDS, (("status", 1), ("machine", 1)), rr.OPEN_INDEX)]


# -- a late result is not delivered to an attempt that is over ----------------------------


def test_the_nodes_own_cancel_does_not_use_up_the_steps_retries(rig) -> None:
    node = rig.node()
    run_id = rig.start(node, timeout_s=600, retry=RetryPolicy(max_attempts=3, backoff_s=300))
    first = rig.agent_run()
    rig.book.runs[first]["deadline"] = None  # a core that is slow to end the run itself
    rig.fake.stop()
    rig.advance(601)
    node.run_once()  # the step times out while the core does not answer
    assert rig.work(run_id)[STATUS] == "retry_wait"
    rig.fake.start()
    node.run_once()  # the cancel hook cancels the run of the attempt that is over
    assert len(rig.cancels(first)) == 1
    node.run_once()  # the run reads cancelled: the record closes, nothing is delivered
    work = rig.work(run_id)
    assert work[STATUS] == "retry_wait"
    assert work[ATTEMPT] == 1
    assert rig.deliveries(run_id) == 0
    closed = next(r for r in rig.records() if r[AGENT_RUN_ID] == first)
    assert closed[STATUS] == rr.TERMINAL
    assert closed["terminal_state"] == "cancelled"
    rig.advance(301)
    node.run_once()  # the retry runs as attempt 2, with a run of its own
    assert rig.work(run_id)[ATTEMPT] == 2
    assert len(rig.book.runs) == 2


# -- a conflict that names the run --------------------------------------------------------


def test_a_conflict_on_the_repeat_keeps_the_run_tracked_and_cancels_it(rig) -> None:
    node = rig.node()
    rig.fake.post_stalls = [0.5] * 3  # the submit takes effect; every answer is lost
    run_id = rig.start(node, timeout_s=600)
    (agent_run,) = rig.book.runs
    rig.advance(5)
    doc = rig.base.get("actors", ACTOR_ID)
    doc["params"]["checkouts"] = {next(iter(doc["params"]["checkouts"])): "/srv/repos/other"}
    doc["updated_at"] = "2026-12-11T00:00:00Z"
    rig.base.put("actors", doc)
    for _ in range(4):
        rig.advance(10)
        node.run_once()
    work = rig.work(run_id)
    assert work[STATUS] == "failed"
    assert "conflict" in work["error"]["message"]
    assert len(rig.book.runs) == 1
    assert len(rig.cancels(agent_run)) == 1  # the run the core holds is stopped
    assert rig.record()[AGENT_RUN_ID] == agent_run
    assert rig.record()[STATUS] == rr.TERMINAL


# -- a refusal while the step waits -------------------------------------------------------


def test_a_refused_read_fails_the_step_and_the_run_is_still_cancelled(rig, monkeypatch) -> None:
    node = rig.node()
    run_id = rig.start(node)
    agent_run = rig.agent_run()
    real = ra.BoundedControlClient.show

    def denied(self, _run_id):
        raise ra.CoreRefused(403, {"code": "denied", "message": "the caller is not allowed"})

    monkeypatch.setattr(ra.BoundedControlClient, "show", denied)
    node.run_once()
    assert rig.work(run_id)[STATUS] == "failed"
    assert rig.record()[STATUS] == rr.SUBMITTED  # still open: the run may be active
    assert len(rig.cancels(agent_run)) == 1
    monkeypatch.setattr(ra.BoundedControlClient, "show", real)
    node.run_once()
    node.run_once()
    assert rig.record()[STATUS] == rr.TERMINAL


# -- the place a stage stopped at survives a record that closed ---------------------------


def test_the_turn_goes_on_after_a_record_that_has_left_the_list(monkeypatch) -> None:
    ticks = iter(range(0, 100000, 8))
    monkeypatch.setattr(hooks.time, "monotonic", lambda: float(next(ticks)))
    records = [
        {"id": name, "created_at": f"2026-12-11T00:00:0{n}Z"} for n, name in enumerate("abcd")
    ]
    hooks._stopped_at.clear()
    first = [r["id"] for r in hooks._in_turn("deliver", HOST, records, 20.0)]
    assert first == ["a", "b"]
    left = [r for r in records if r["id"] != "b"]  # b was delivered and closed
    second = [r["id"] for r in hooks._in_turn("deliver", HOST, left, 20.0)]
    assert second == ["c", "d"]
    hooks._stopped_at.clear()


def test_a_record_that_got_its_run_id_meanwhile_is_not_closed_as_abandoned() -> None:
    store = MemoryStore()
    rec = rr.write_record(store, run_id="r", step_id="s", attempt=1, actor="a", machine=HOST)
    rr.set_agent_run_id(store, rec["id"], "run_1")
    got = rr.mark_terminal(store, rec["id"], hooks.ABANDONED, only_without_run=True)
    assert got[STATUS] == rr.SUBMITTED
