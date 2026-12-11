"""Read model: a workflow run's steps with the culture-agents run each one waits on.

A step that dispatches an agent through ``RunAgentActor`` keeps its culture-agents run id in
the record of the attempt (collection ``agent_run_records``), not in the step's own state: the
engine's step document has no such field. ``GET /runs/{id}`` joins the latest attempt's record
onto the step as ``agent_run`` so an operator can watch or cancel the run from the ``agents``
CLI while the step waits. Read only; the run token is not in the record and never served.
"""

from __future__ import annotations

from typing import Any

from culture_rules.actors.run_records import AGENT_RUN_RECORDS
from culture_rules.store.port import StoragePort

_FIELDS = ("agent_run_id", "status", "terminal_state", "machine", "actor", "attempt")


def _latest_by_step(store: StoragePort, run_id: str) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for rec in store.find(AGENT_RUN_RECORDS, {"run_id": run_id}):
        held = latest.get(rec.get("step_id"))
        if held is None or int(rec.get("attempt") or 0) > int(held.get("attempt") or 0):
            latest[rec.get("step_id")] = rec
    return latest


def with_agent_runs(store: StoragePort, run: dict[str, Any]) -> dict[str, Any]:
    """``run`` with ``agent_run`` on each step that has a record (a copy; nothing is stored)."""
    steps = run.get("steps")
    if not isinstance(steps, list) or not steps:
        return run
    records = _latest_by_step(store, str(run.get("id")))
    if not records:
        return run
    out_steps = []
    for st in steps:
        rec = records.get(st.get("key")) if isinstance(st, dict) else None  # a record's step_id
        out_steps.append(
            st if rec is None else {**st, "agent_run": {k: rec.get(k) for k in _FIELDS}}
        )
    return {**run, "steps": out_steps}
