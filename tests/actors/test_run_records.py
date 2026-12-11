"""t8: the record of a submitted agent run, in its own collection (c3, c28, h20)."""

from __future__ import annotations

import pytest

from culture_rules.actors import run_records as rr
from culture_rules.store.memory import MemoryStore

WF_RUN = "run_1"
STEP = "s1"
ACTOR = "worker"
NODE = "node-a"
OTHER_NODE = "node-b"
AR_1, AR_2 = "ar_1", "ar_2"
SUCCEEDED = "succeeded"


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


def _write(store: MemoryStore, *, attempt: int = 1, machine: str = NODE) -> dict:
    return rr.write_record(
        store, run_id=WF_RUN, step_id=STEP, attempt=attempt, actor=ACTOR, machine=machine
    )


def test_record_before_submit_names_everything_but_the_run_id(store):
    doc = _write(store)
    assert doc["id"] == rr.record_id(WF_RUN, STEP, 1)
    assert doc["run_id"] == WF_RUN
    assert doc["step_id"] == STEP
    assert doc["attempt"] == 1
    assert doc["actor"] == ACTOR
    assert doc["machine"] == NODE
    assert doc["agent_run_id"] is None
    assert doc["status"] == rr.SUBMITTING


def test_record_lives_in_its_own_collection(store):
    _write(store)
    assert store.get(rr.AGENT_RUN_RECORDS, rr.record_id(WF_RUN, STEP, 1)) is not None
    assert rr.AGENT_RUN_RECORDS != "bridge_invocations"
    assert store.find("bridge_invocations") == []


def test_write_is_idempotent_and_keeps_the_run_id(store):
    first = _write(store)
    rr.set_agent_run_id(store, first["id"], AR_1)
    again = _write(store)
    assert again["agent_run_id"] == AR_1
    assert len(store.find(rr.AGENT_RUN_RECORDS)) == 1


def test_attempts_get_distinct_records(store):
    assert _write(store, attempt=1)["id"] != _write(store, attempt=2)["id"]


def test_set_agent_run_id_then_terminal(store):
    rec = _write(store)
    sent = rr.set_agent_run_id(store, rec["id"], AR_1)
    assert sent["agent_run_id"] == AR_1
    assert sent["status"] == rr.SUBMITTED
    done = rr.mark_terminal(store, rec["id"], SUCCEEDED)
    assert done["status"] == rr.TERMINAL
    assert done["terminal_state"] == SUCCEEDED


def test_set_agent_run_id_refuses_a_different_id(store):
    rec = _write(store)
    rr.set_agent_run_id(store, rec["id"], AR_1)
    with pytest.raises(rr.RunRecordError):
        rr.set_agent_run_id(store, rec["id"], AR_2)
    assert rr.set_agent_run_id(store, rec["id"], AR_1)["agent_run_id"] == AR_1


def test_unknown_record_is_none(store):
    assert rr.get_record(store, "nope") is None
    assert rr.set_agent_run_id(store, "nope", AR_1) is None
    assert rr.mark_terminal(store, "nope", "failed") is None


def test_list_open_is_this_machines_non_terminal_records(store):
    mine = _write(store, attempt=1)
    done = _write(store, attempt=2)
    rr.mark_terminal(store, done["id"], "failed")
    _write(store, attempt=3, machine=OTHER_NODE)
    open_ids = [d["id"] for d in rr.list_open(store, NODE)]
    assert open_ids == [mine["id"]]


def test_mark_terminal_twice_keeps_the_first_state(store):
    rec = _write(store)
    rr.mark_terminal(store, rec["id"], SUCCEEDED)
    again = rr.mark_terminal(store, rec["id"], "failed")
    assert again["terminal_state"] == SUCCEEDED


@pytest.mark.parametrize("field", ["run_id", "step_id", "actor", "machine"])
def test_blank_fields_are_refused(store, field):
    args = {"run_id": WF_RUN, "step_id": STEP, "attempt": 1, "actor": ACTOR, "machine": NODE}
    args[field] = ""
    with pytest.raises(rr.RunRecordError):
        rr.write_record(store, **args)
