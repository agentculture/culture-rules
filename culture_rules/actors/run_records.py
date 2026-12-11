"""The record of a submitted culture-agents run, kept in the store (spec c3).

A node that submits an agent run to culture-agents' core writes one record *before* the
submit, with no run id yet, sets the run id once the core answers, and marks the record
terminal when the run is. The node reads its own open records each cycle, so a restart of the
node or of the core loses no step: nothing is held only in memory.

Two names are kept apart. ``run_id`` is the *workflow* run (culture-rules' own, as in the
bridge invocations); ``agent_run_id`` is the culture-agents run the core returned.

A record never holds the run token (spec c28): the store is replicated to every member of the
replica set, and the token lives in :mod:`culture_rules.actors.run_tokens`. Nothing here takes
a token. Standard library only.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Any

from culture_rules.store.port import DuplicateKeyError, StoragePort

AGENT_RUN_RECORDS = "agent_run_records"
"""The store collection (its own; not ``bridge_invocations``)."""
RECORD_SCHEMA_VERSION = 1

SUBMITTING, SUBMITTED, TERMINAL = "submitting", "submitted", "terminal"
"""Before the core answered (the run id is unknown), after it did, and once the run ended."""

__all__ = [
    "AGENT_RUN_RECORDS",
    "SUBMITTING",
    "SUBMITTED",
    "TERMINAL",
    "RunRecordError",
    "record_id",
    "write_record",
    "get_record",
    "set_agent_run_id",
    "mark_terminal",
    "list_open",
]


class RunRecordError(ValueError):
    """A record was asked for something it cannot hold."""


def record_id(run_id: str, step_id: str, attempt: int) -> str:
    """Deterministic store id of one step attempt's record."""
    digest = hashlib.sha256(f"{run_id}:{step_id}:{attempt}".encode()).hexdigest()[:24]
    return f"arr_{digest}"


def _require_text(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RunRecordError(f"{name} must be a non-empty string")
    return value


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _ensure(store: StoragePort) -> None:
    ensure = getattr(store, "ensure_collections", None)
    if callable(ensure):
        ensure(AGENT_RUN_RECORDS)


OPEN_INDEX = "agent_run_records_status_machine"
_indexed: set[int] = set()  # stores whose index was asked for by this process


def _ensure_open_index(store: StoragePort) -> None:
    """The index the node's two queries use (by status, and by status and machine); a store
    without ``ensure_index`` (the in-memory one) needs none."""
    ensure = getattr(store, "ensure_index", None)
    if callable(ensure) and id(store) not in _indexed:
        ensure(AGENT_RUN_RECORDS, [("status", 1), ("machine", 1)], name=OPEN_INDEX)
        _indexed.add(id(store))


def write_record(
    store: StoragePort,
    *,
    run_id: str,
    step_id: str,
    attempt: int,
    actor: str,
    machine: str,
    socket: str | None = None,
) -> dict[str, Any]:
    """Write the record for one step attempt, before the submit; return it.

    Idempotent: a repeat for the same attempt returns the stored record unchanged (including
    a run id already set), so a retry after a crash never forgets a submitted run. The first
    write fixes the attempt's ``machine`` and control ``socket``: every later try of the
    attempt is judged against them, whatever the actor's document says by then.
    """
    for name, value in (
        ("run_id", run_id),
        ("step_id", step_id),
        ("actor", actor),
        ("machine", machine),
    ):
        _require_text(name, value)
    if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 1:
        raise RunRecordError("attempt must be an integer of 1 or more")
    _ensure(store)
    doc = {
        "id": record_id(run_id, step_id, attempt),
        "schema_version": RECORD_SCHEMA_VERSION,
        "run_id": run_id,
        "step_id": step_id,
        "attempt": attempt,
        "actor": actor,
        "machine": machine,
        "socket": socket,
        "agent_run_id": None,
        "status": SUBMITTING,
        "terminal_state": None,
        "created_at": _now(),
    }
    try:
        return store.insert(AGENT_RUN_RECORDS, doc)
    except DuplicateKeyError:
        existing = store.get(AGENT_RUN_RECORDS, doc["id"])
        if existing is None:  # deleted between the two calls; not expected
            raise RunRecordError("record vanished during write") from None
        return existing


def get_record(store: StoragePort, rec_id: str) -> dict[str, Any] | None:
    """The record, or None."""
    return store.get(AGENT_RUN_RECORDS, rec_id)


def set_agent_run_id(store: StoragePort, rec_id: str, agent_run_id: str) -> dict[str, Any] | None:
    """Set the core's run id on a record (None if there is no such record).

    Setting the same id again is a no-op; a different id is an error: a record names one run.
    """
    _require_text("agent_run_id", agent_run_id)
    current = store.get(AGENT_RUN_RECORDS, rec_id)
    if current is None:
        return None
    held = current.get("agent_run_id")
    if held is not None:
        if held != agent_run_id:
            raise RunRecordError("record already names a different agent run")
        return current
    res = store.update_if(
        AGENT_RUN_RECORDS,
        rec_id,
        {"agent_run_id": None},
        # a record closed before its submit was answered is open again with its run
        {
            "agent_run_id": agent_run_id,
            "status": SUBMITTED,
            "terminal_state": None,
            "terminal_at": None,
        },
    )
    if res.won:
        return res.document
    return set_agent_run_id(store, rec_id, agent_run_id)  # lost a race: re-read, re-check


def mark_terminal(
    store: StoragePort, rec_id: str, state: str, *, only_without_run: bool = False
) -> dict[str, Any] | None:
    """Mark the record terminal with the run's terminal state; the first state wins.

    With ``only_without_run`` the record is closed only while it names no run: a run id set
    meanwhile (by another process) keeps it open.
    """
    _require_text("state", state)
    current = store.get(AGENT_RUN_RECORDS, rec_id)
    if current is None or current["status"] == TERMINAL:
        return current
    expected: dict[str, Any] = {"status": current["status"]}
    if only_without_run:
        if current.get("agent_run_id") is not None:
            return current
        expected["agent_run_id"] = None
    res = store.update_if(
        AGENT_RUN_RECORDS,
        rec_id,
        expected,
        {"status": TERMINAL, "terminal_state": state, "terminal_at": _now()},
    )
    return res.document if res.won else store.get(AGENT_RUN_RECORDS, rec_id)


def list_open(store: StoragePort, machine: str) -> list[dict[str, Any]]:
    """This machine's records that are not terminal, oldest first."""
    _require_text("machine", machine)
    _ensure_open_index(store)
    found: list[dict[str, Any]] = []
    for status in (SUBMITTING, SUBMITTED):  # asked by status: finished records are not read
        found.extend(store.find(AGENT_RUN_RECORDS, {"machine": machine, "status": status}))
    return sorted(found, key=lambda d: (str(d.get("created_at")), d["id"]))
