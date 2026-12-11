"""``GET /runs/{id}``: a waiting step shows its culture-agents run id before the run ends."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from culture_rules.actors import run_records as rr  # noqa: E402
from culture_rules.engine.runs import RUNS_COLLECTION  # noqa: E402

WR = "run_wf1"
AGENT_RUN = "run_agent_0001"
TOKEN_FIELDS = ("token", "run_token")


def put_run(store, steps):
    store.put(RUNS_COLLECTION, {"id": WR, "status": "running", "steps": steps})


def waiting(step_id="a", key=None):
    return {"key": key or step_id, "def": step_id, "status": "running", "attempt": 1}


def record(store, *, step_id="a", attempt=1, run_id=None):
    rec = rr.write_record(
        store, run_id=WR, step_id=step_id, attempt=attempt, actor="agent1", machine="thor"
    )
    if run_id:
        rr.set_agent_run_id(store, rec["id"], run_id)
    return rec


def step_of(client, key="a"):
    answer = client.get(f"/runs/{WR}")
    assert answer.status_code == 200, answer.text
    return next(s for s in answer.json()["steps"] if s["key"] == key)


def test_the_waiting_step_shows_the_agent_run_id_before_the_run_ends(store, client):
    put_run(store, [waiting()])
    record(store, run_id=AGENT_RUN)
    got = step_of(client)
    assert got["status"] == "running"
    assert got["agent_run"]["agent_run_id"] == AGENT_RUN
    assert got["agent_run"]["machine"] == "thor"
    assert got["agent_run"]["status"] == rr.SUBMITTED


def test_the_workflow_run_id_is_not_mixed_up_with_it(store, client):
    put_run(store, [waiting()])
    record(store, run_id=AGENT_RUN)
    answer = client.get(f"/runs/{WR}").json()
    assert answer["id"] == WR
    assert "agent_run_id" not in answer


def test_a_step_without_a_record_is_unchanged(store, client):
    put_run(store, [waiting("a"), waiting("b")])
    record(store, step_id="a", run_id=AGENT_RUN)
    assert "agent_run" not in step_of(client, "b")


def test_before_the_core_answers_the_run_id_is_null(store, client):
    put_run(store, [waiting()])
    record(store)
    got = step_of(client)["agent_run"]
    assert got["agent_run_id"] is None
    assert got["status"] == rr.SUBMITTING


def test_the_latest_attempt_wins(store, client):
    put_run(store, [waiting()])
    record(store, attempt=1, run_id="run_agent_old")
    record(store, attempt=2, run_id=AGENT_RUN)
    assert step_of(client)["agent_run"]["agent_run_id"] == AGENT_RUN


def test_a_terminal_record_shows_its_state(store, client):
    put_run(store, [waiting()])
    rec = record(store, run_id=AGENT_RUN)
    rr.mark_terminal(store, rec["id"], "succeeded")
    got = step_of(client)["agent_run"]
    assert got["status"] == rr.TERMINAL
    assert got["terminal_state"] == "succeeded"


def test_no_token_field_is_served(store, client):
    put_run(store, [waiting()])
    record(store, run_id=AGENT_RUN)
    got = step_of(client)["agent_run"]
    for name in TOKEN_FIELDS:
        assert name not in got


def test_the_read_does_not_change_the_stored_run(store, client):
    put_run(store, [waiting()])
    record(store, run_id=AGENT_RUN)
    step_of(client)
    assert "agent_run" not in store.get(RUNS_COLLECTION, WR)["steps"][0]


def test_each_iteration_of_a_loop_shows_its_own_agent_run(store, client):
    """A record's step_id is the step's execution key, not its definition id."""
    keys = ("loop[0]/body", "loop[1]/body")
    put_run(store, [waiting("body", key=k) for k in keys] + [waiting("body")])
    for n, key in enumerate(keys):
        record(store, step_id=key, run_id=f"run_agent_loop{n}")
    record(store, step_id="body", run_id=AGENT_RUN)  # a top-level step with the same def id
    for n, key in enumerate(keys):
        assert step_of(client, key)["agent_run"]["agent_run_id"] == f"run_agent_loop{n}"
    assert step_of(client, "body")["agent_run"]["agent_run_id"] == AGENT_RUN
