"""t12: the node's two hooks for the agent actor that runs a step as a culture-agents run
(c11, h9, c33, h25, c5, c6, h6).

The wait hook reads each open record of this machine once per cycle and delivers a terminal
state to its step; the cancel hook cancels the run of a record whose step attempt is over, and
only such a run. Both act only for an actor pinned to the node's own machine. The core is a
fake on a Unix socket with a stateful handler; a node is a real :class:`Node` over a shared
store (``tests/actors/run_agent_rig.py``).
"""

from __future__ import annotations

import json
import logging
import os
import time

import pytest

from culture_rules.actors import run_agent as ra
from culture_rules.actors import run_agent_hooks as hooks
from culture_rules.actors import run_records as rr
from culture_rules.actors.agents_client import ControlClient
from culture_rules.engine.runs import Containment
from culture_rules.store.port import StoreError
from tests.actors.run_agent_rig import (
    ACTOR_ID,
    AGENT,
    CHECKOUT,
    COMMIT,
    HARNESS,
    HOST,
    OTHER_HOST,
    Rig,
)

STATUS, STATE, WAITING = "status", "state", "waiting"
SUCCEEDED, CANCELLED = "succeeded", "cancelled"
AGENT_RUN_ID, TERMINAL_STATE = "agent_run_id", "terminal_state"
OPS = "ops@test"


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


# -- the wait hook (c11) -------------------------------------------------------------------


def test_each_cycle_reads_every_open_record_of_this_machine_once(rig, node) -> None:
    first = rig.start(node, run_id="wr-a")
    second = rig.start(node, run_id="wr-b")
    runs = sorted(rig.book.runs)
    assert len(runs) == 2
    before = {r: rig.shows(r) for r in runs}
    node.run_once()
    assert {r: rig.shows(r) - before[r] for r in runs} == {runs[0]: 1, runs[1]: 1}
    assert rig.work(first)[STATUS] == WAITING
    assert rig.work(second)[STATUS] == WAITING


def test_a_terminal_state_is_delivered_to_the_step_once(rig, node) -> None:
    run_id = rig.start(node)
    agent_run = rig.agent_run()
    assert rig.tokens.read(agent_run) is not None
    rig.book.finish(agent_run, SUCCEEDED, commits=[COMMIT], final_message="done")
    node.run_once()
    node.run_once()
    assert rig.deliveries(run_id) == 1
    work = rig.work(run_id)
    assert work[STATUS] == SUCCEEDED
    assert work["outputs"][STATE] == SUCCEEDED
    assert rig.run(run_id)[STATUS] == SUCCEEDED
    record = rig.record()
    assert record[STATUS] == rr.TERMINAL
    assert record[TERMINAL_STATE] == SUCCEEDED
    assert rig.tokens.read(agent_run) is None  # the token file goes with the run


def test_two_nodes_on_one_machine_racing_deliver_once(rig, node) -> None:
    run_id = rig.start(node)
    rig.book.finish(rig.agent_run(), SUCCEEDED, commits=[COMMIT])
    twin = rig.node()
    stale = rr.list_open(rig.base, HOST)  # both read the open records before either delivers
    for each in (node, twin):
        adapter = each._run_agent_adapter(ACTOR_ID)
        for record in stale:
            adapter.deliver(record, each.executor)
    assert rig.deliveries(run_id) == 1
    assert rig.work(run_id)[STATUS] == SUCCEEDED
    assert rig.record()[TERMINAL_STATE] == SUCCEEDED


def test_a_node_on_another_machine_leaves_the_run_alone(rig, node) -> None:
    run_id = rig.start(node)
    agent_run = rig.agent_run()
    rig.book.finish(agent_run, SUCCEEDED, commits=[COMMIT])
    shows = rig.shows(agent_run)
    elsewhere = rig.node(OTHER_HOST)
    elsewhere.run_once()
    elsewhere.run_once()
    assert rig.shows(agent_run) == shows
    assert rig.record()[STATUS] == rr.SUBMITTED
    assert rig.work(run_id)[STATUS] == WAITING
    node.run_once()
    assert rig.work(run_id)[STATUS] == SUCCEEDED


def test_an_actor_pinned_elsewhere_since_is_still_served_on_its_records_machine(rig, node) -> None:
    # the record's machine holds the run's token file and socket: its node delivers the run
    # even after the actor moved (before 0.50.0 the record was left alone)
    run_id = rig.start(node)
    agent_run = rig.agent_run()
    rig.book.finish(agent_run, SUCCEEDED, commits=[COMMIT])
    rig.put_actor(machine_name=OTHER_HOST)
    assert node._run_agent_adapter(ACTOR_ID) is not None
    elsewhere = rig.node(OTHER_HOST)
    elsewhere.run_once()  # the new machine's node never reads the old machine's records
    assert rig.work(run_id)[STATUS] == WAITING
    node.run_once()
    assert rig.work(run_id)[STATUS] == SUCCEEDED
    assert rig.record()["terminal_state"] == SUCCEEDED


def test_an_unpinned_actor_is_not_served_by_the_hooks(rig, node) -> None:
    rig.start(node)
    rig.put_actor(machine_name=None)
    assert node._run_agent_adapter(ACTOR_ID) is None


def test_only_the_new_actor_is_served_by_the_hooks() -> None:
    assert hooks.run_agent_port(object()) is None
    assert hooks.run_agent_port(None) is None


def test_a_failure_on_one_record_does_not_stop_the_others(rig, node, monkeypatch) -> None:
    first = rig.start(node, run_id="wr-a")
    second = rig.start(node, run_id="wr-b")
    for agent_run in rig.book.runs:
        rig.book.finish(agent_run, SUCCEEDED, commits=[COMMIT])
    failing = rr.record_id(first, "work", 1)
    real = ra.RunAgentActor.deliver

    def deliver(self, record, executor):
        if record["id"] == failing:
            raise StoreError("write conflict")
        return real(self, record, executor)

    monkeypatch.setattr(ra.RunAgentActor, "deliver", deliver)
    report = node.run_once()
    assert report.errors == []
    assert rig.work(second)[STATUS] == SUCCEEDED
    assert rig.work(first)[STATUS] == WAITING
    monkeypatch.setattr(ra.RunAgentActor, "deliver", real)
    node.run_once()
    assert rig.work(first)[STATUS] == SUCCEEDED
    assert rig.deliveries(first) == 1


# -- the cancel hook (c11, c33, h25, c5) ---------------------------------------------------


def test_a_live_attempt_is_not_cancelled(rig, node) -> None:
    rig.start(node)
    node.run_once()
    node.run_once()
    assert rig.cancels(rig.agent_run()) == []


def test_a_cancelled_step_cancels_its_run_once_with_its_token(rig, node) -> None:
    run_id = rig.start(node)
    agent_run = rig.agent_run()
    kept = rig.book.tokens[agent_run]
    Containment(rig.base, clock=rig.clock).cancel(run_id, OPS)
    node.run_once()
    (cancel,) = rig.cancels(agent_run)
    assert cancel["body"]["run_token"] == kept
    assert "without_token" not in cancel["body"]
    assert "run_cancelled" in cancel["body"]["reason"]
    record = rig.record()
    assert record["cancel_sent_at"]
    assert record["cancel_reason"] == "run_cancelled"
    node.run_once()
    node.run_once()
    assert len(rig.cancels(agent_run)) == 1
    record = rig.record()  # the next read found the run cancelled and closed the record
    assert record[TERMINAL_STATE] == CANCELLED
    assert rig.tokens.read(agent_run) is None


def test_a_superseded_attempt_cancels_its_run(rig, node) -> None:
    run_id = rig.start(node)
    agent_run = rig.agent_run()
    run = rig.run(run_id)
    for st in run["steps"]:
        if st["key"] == "work":
            st["attempt"] = 2  # a newer attempt of the step runs
    rig.base.put("runs", run)
    assert hooks.attempt_over(rig.base, rig.record()) == "superseded"
    node.run_once()
    assert len(rig.cancels(agent_run)) == 1


def test_a_run_started_beside_from_another_caller_is_still_running(rig, node) -> None:
    run_id = rig.start(node)
    agent_run = rig.agent_run()
    cli = rig.client({"kind": "operator", "id": "operator"})
    beside = cli.submit(AGENT, HARNESS, CHECKOUT, "a run from the agents CLI").run["id"]
    Containment(rig.base, clock=rig.clock).cancel(run_id, OPS)
    node.run_once()
    node.run_once()
    assert len(rig.cancels(agent_run)) == 1
    assert rig.cancels(beside) == []
    assert cli.show(beside)["terminal"] is not True
    assert cli.show(agent_run)["terminal"] is True


def test_a_lost_token_cancels_as_the_sockets_owner(rig, node) -> None:
    run_id = rig.start(node)
    agent_run = rig.agent_run()
    rig.tokens.remove(agent_run)  # as when the submit's first answer was lost
    Containment(rig.base, clock=rig.clock).cancel(run_id, OPS)
    node.run_once()
    (cancel,) = rig.cancels(agent_run)
    assert cancel["body"]["without_token"] is True
    assert "run_token" not in cancel["body"]
    assert rig.record()["cancel_without_token"] is True


def test_a_core_that_does_not_answer_gets_a_few_tries_then_none(rig, node) -> None:
    run_id = rig.start(node)
    Containment(rig.base, clock=rig.clock).cancel(run_id, OPS)
    rig.fake.stop()
    for _ in range(hooks.CANCEL_ATTEMPTS + 2):
        node.run_once()
    record = rig.record()
    assert record["cancel_attempts"] == hooks.CANCEL_ATTEMPTS
    assert not record.get("cancel_sent_at")


def test_a_refused_cancel_is_not_asked_again(rig, node) -> None:
    run_id = rig.start(node)
    agent_run = rig.agent_run()
    rig.tokens.save(agent_run, os.urandom(16).hex())  # not the run's token: denied
    Containment(rig.base, clock=rig.clock).cancel(run_id, OPS)
    node.run_once()
    node.run_once()
    assert rig.cancels(agent_run) != []
    assert len(rig.cancels(agent_run)) == 1
    assert rig.record()["cancel_refused"] == "denied"


def test_a_record_with_no_run_id_whose_attempt_is_over_is_closed(rig, node) -> None:
    run_id = rig.begin(node)
    rr.write_record(
        rig.base, run_id=run_id, step_id="work", attempt=1, actor=ACTOR_ID, machine=HOST
    )
    Containment(rig.base, clock=rig.clock).cancel(run_id, OPS)
    node.run_once()
    record = rig.record()
    assert record[TERMINAL_STATE] == hooks.ABANDONED
    assert rig.book.runs == {}


# -- the client owns no session (c6, h6) ---------------------------------------------------


@pytest.mark.parametrize("name", ["steer", "answer"])
def test_the_client_has_no_steer_and_no_answer_call(name) -> None:
    assert not hasattr(ControlClient, name)
    assert not hasattr(ra.BoundedControlClient, name)
    assert not hasattr(ra.RunAgentActor, name)
    assert not hasattr(hooks, name)


def test_stopping_the_node_leaves_an_active_run_running(rig, node) -> None:
    rig.start(node)
    agent_run = rig.agent_run()
    rig.book.set_running(agent_run)
    node.stop()
    node.run(idle=0.0, max_cycles=1)  # returns, closes its listeners: the node is stopped
    assert rig.book.runs[agent_run][STATE] == "running"
    assert rig.cancels(agent_run) == []
    assert rig.record()[STATUS] == rr.SUBMITTED


# -- the token stays in its file (c5) ------------------------------------------------------


def test_the_token_is_in_no_store_document_and_no_log_line(rig, node, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    run_id = rig.start(node)
    agent_run = rig.agent_run()
    kept = rig.book.tokens[agent_run]
    Containment(rig.base, clock=rig.clock).cancel(run_id, OPS)
    node.run_once()
    node.run_once()
    for collection in (rr.AGENT_RUN_RECORDS, "runs", "audit"):
        assert kept not in json.dumps(rig.base.find(collection), default=str)
    assert kept not in caplog.text


# -- token files nothing else cleans up ----------------------------------------------------


def _orphan(rig, name: str, age_s: float) -> str:
    path = rig.tokens.directory / name
    rig.tokens.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(os.urandom(8).hex() + "\n", encoding="utf-8")
    path.chmod(0o600)
    then = time.time() - age_s
    os.utime(path, (then, then))
    return str(path)


def test_an_old_token_file_no_open_record_names_is_swept(rig, node) -> None:
    rig.start(node)
    agent_run = rig.agent_run()
    old = _orphan(rig, "thor-culture-agents.run.ORPHAN", hooks.TOKEN_SWEEP_GRACE_S + 60)
    temp = _orphan(rig, ".thor-culture-agents.run.X.123.tmp", hooks.TOKEN_SWEEP_GRACE_S + 60)
    young = _orphan(rig, "thor-culture-agents.run.YOUNG", 5)
    os.utime(rig.tokens.path_for(agent_run), (0, 0))  # old, but named by an open record
    node.run_once()
    assert not os.path.exists(old)
    assert not os.path.exists(temp)
    assert os.path.exists(young)
    assert rig.tokens.read(agent_run) is not None


def test_no_file_is_swept_while_a_record_waits_for_its_run_id(rig, node) -> None:
    run_id = rig.begin(node)
    rr.write_record(
        rig.base, run_id=run_id, step_id="work", attempt=1, actor=ACTOR_ID, machine=HOST
    )
    old = _orphan(rig, "thor-culture-agents.run.ORPHAN", hooks.TOKEN_SWEEP_GRACE_S + 60)
    assert hooks.sweep_token_files(rig.base, [rig.tokens], HOST) == 0
    assert os.path.exists(old)


def test_a_missing_token_directory_sweeps_nothing(rig) -> None:
    assert hooks.sweep_token_files(rig.base, [rig.tokens], HOST) == 0
