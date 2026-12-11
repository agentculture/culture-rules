"""The node's two hooks for the agent actor that runs a step as a culture-agents run (c11).

Beside the bridge's hooks (:func:`~culture_rules.actors.agent.redeliver_bridge` and
:func:`~culture_rules.actors.agent.cancel_orphans`), a node calls, every cycle:

* :func:`deliver_open_runs` (the wait hook, before the executor is driven): every open record
  of this machine (:func:`~culture_rules.actors.run_records.list_open`) is read once from the
  core and, when its run is over, the run's terminal state is delivered to the step
  (:func:`~culture_rules.actors.run_agent.deliver_record`). A step finishes once: the delivery
  names its attempt, ``Executor.deliver`` changes a run once, and the record is marked
  terminal after the delivery, so a node that dies in between delivers again next cycle and
  changes nothing.
* :func:`cancel_ended_runs` (the cancel hook, after the executor is driven): the run of a
  record whose step attempt is over (:func:`attempt_over`: the step was cancelled, timed out
  or failed, the workflow run ended, or a newer attempt of the step runs) is cancelled with
  its kept token, or, when no usable token is kept, as the socket's owner without it (c5).
  Then :func:`sweep_token_files` removes token files nothing else will.

Both read only this machine's records (the record's ``machine`` is where its attempt was
sent, so its token file and socket are here) and act only for an actor ``adapters(actor_id)``
answers: the node passes a function that answers the actor's
:class:`~culture_rules.actors.run_agent.RunAgentActor` for a stored, pinned actor, wherever it
is pinned now (h9), and ``None`` otherwise. An actor pinned to another machine after an attempt
was sent leaves that attempt's record to this machine's node, which delivers, cancels or
closes it; its new attempts run on the new machine. The cancel hook takes run ids from this
node's records and from nowhere else: as the socket's owner it could cancel any run on the
core, so a run another caller started beside it is never named (c33). Neither hook steers,
answers or supervises a run, and a stop of the node leaves a run running (c6): there is no
steer or answer call to make.

A core that does not answer changes nothing (no state is invented) and a store that does not
answer fails the stage, which the node records and retries next cycle. A failure for one
record is logged (never with a token) and the other records go on.

Limits an operator must know:

* A record whose actor was deleted, disabled or unpinned is left alone; its step ends by its
  own deadline and its run by the run's deadline.
* The core is asked to cancel one run at most :data:`CANCEL_ATTEMPTS` times; a core down for
  longer leaves the run to end by its own deadline (the step's less the margin).
* A record with no run id whose attempt is over (its submit never answered) is closed as
  :data:`~culture_rules.actors.run_agent.ABANDONED`: its run, if the core made one, is not
  known and ends by its deadline.

Standard library only.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from culture_rules.actors import run_records as rr
from culture_rules.actors.agents_client import BadAnswer, CoreRefused, CoreUnavailable
from culture_rules.actors.run_agent import ABANDONED, SENT, SENT_WITHOUT_TOKEN, RunAgentActor
from culture_rules.actors.run_tokens import RunTokenError, RunTokenStore
from culture_rules.store.port import StoreError

__all__ = [
    "ABANDONED",
    "CANCEL_ATTEMPTS",
    "STAGE_BUDGET_S",
    "TOKEN_SWEEP_GRACE_S",
    "attempt_over",
    "cancel_ended_runs",
    "deliver_open_runs",
    "run_agent_port",
    "sweep_token_files",
    "token_stores",
]

log = logging.getLogger(__name__)

CANCEL_ATTEMPTS = 5
"""How many times the cancel hook asks the core to cancel one run (as the bridge's hook)."""
TOKEN_SWEEP_GRACE_S = 3600.0
"""A token file younger than this is never swept: another node process sharing the token
directory may have saved it a moment before writing its run id on the record."""

STAGE_BUDGET_S = 20.0
"""After this long in one node cycle, a hook starts no further record."""
_stopped_at: dict[tuple[str, str], tuple[str, str]] = {}
"""Per stage and machine, the last record handled by a cycle that ran out of budget."""

Adapters = Callable[[Any], "RunAgentActor | None"]
"""``adapters(actor_id)``: the actor's adapter when this node may act for it, else ``None``."""

_AGENT_RUN_ID = "agent_run_id"
_STATUS, _TRIES = "status", "cancel_attempts"
_HOOK_ERRORS = (
    StoreError,
    RunTokenError,
    CoreUnavailable,
    CoreRefused,
    BadAnswer,
    OSError,
    ValueError,
    LookupError,
    TypeError,
)
"""What one record's failure may raise (a store, token file, core or adapter factory error);
it is logged and the other records go on."""
_LIVE_STEP = ("waiting", "dispatching", "blocked")
"""A blocked step, and a pending one marked ``resume``, ask again as the same attempt with
the same key (the core did not answer or said wait), so their record is still live."""


def run_agent_port(adapter: Any) -> RunAgentActor | None:
    """``adapter`` when it is the agent actor that runs a step as a culture-agents run.

    How a node tells the new actor from the others it routes (a bridge, colleague, a runner):
    by the adapter its factory built, not by the stored document's fields.
    """
    return adapter if isinstance(adapter, RunAgentActor) else None


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _log_failure(what: str, record: Mapping[str, Any], exc: BaseException) -> None:
    # the record id and the kind of failure: never a token (none is in the store or the
    # client's errors, and the message of a token store error never carries one)
    log.warning(
        "the %s of run record %s failed: %s: %s", what, record.get("id"), type(exc).__name__, exc
    )


# ------------------------------------------------------------------------- the wait hook


def _in_turn(
    stage: str, machine: str, records: list[dict[str, Any]], budget_s: float
) -> Iterable[dict[str, Any]]:
    """``records`` one by one, starting after the record the stage stopped at last cycle;
    no new record is started once ``budget_s`` seconds have passed.

    A core that is slow to answer costs up to a few request timeouts for each record. The
    budget keeps one stage from holding the node's cycle (and every other workflow) for the
    whole backlog; the turn order makes the records it did not reach come first next cycle.
    The record in hand is finished, so a stage may run past the budget by one record's
    requests. The place is kept per stage and machine in this process.
    """
    cursor = _stopped_at.pop((stage, machine), None)
    # ``records`` are in (created_at, id) order, so the place after the last handled record
    # is found by that order even when the record itself is closed and gone from the list
    start = 0 if cursor is None else sum(1 for r in records if _order(r) <= cursor)
    began = time.monotonic()
    for record in records[start:] + records[:start]:
        if time.monotonic() - began > budget_s:
            log.warning(
                "the %s stage started no new record after %.0f s; the rest come first next "
                "cycle",
                stage,
                budget_s,
            )
            return
        yield record
        _stopped_at[(stage, machine)] = _order(record)
    _stopped_at.pop((stage, machine), None)


def _order(record: Mapping[str, Any]) -> tuple[str, str]:
    return (str(record.get("created_at")), str(record["id"]))


def deliver_open_runs(
    store: Any,
    executor: Any,
    adapters: Adapters,
    machine: str,
    *,
    budget_s: float | None = None,
) -> int:
    """Read the open records of ``machine`` once each, for at most the stage's budget, and
    deliver each run that is over; answer how many deliveries changed a run."""
    budget_s = STAGE_BUDGET_S if budget_s is None else budget_s
    changed = 0
    for record in _in_turn("deliver", machine, rr.list_open(store, machine), budget_s):
        try:
            adapter = adapters(record.get("actor"))
            if adapter is None:
                continue
            if record.get(_AGENT_RUN_ID) and attempt_over(store, record) is not None:
                adapter.close_over(record)  # a late result is not this attempt's any more
            elif adapter.deliver(record, executor):
                changed += 1
        except _HOOK_ERRORS as exc:
            _log_failure("delivery", record, exc)
    return changed


# ----------------------------------------------------------------------- the cancel hook


def attempt_over(store: Any, record: Mapping[str, Any]) -> str | None:
    """Why the step attempt behind a record is over, or ``None`` while it is the live attempt
    of a running workflow run's step: ``waiting``, ``dispatching``, or queued to ask again as
    the same attempt (``blocked``, or ``pending`` with ``resume``)."""
    from culture_rules.engine.runs import RUNS_COLLECTION, step_state  # noqa: PLC0415

    run = store.get(RUNS_COLLECTION, record.get("run_id") or "")
    if run is None:
        return "run_gone"
    if run.get(_STATUS) != "running":
        return f"run_{run.get('status')}"
    st = step_state(run, str(record.get("step_id")))
    if st is None:
        return "step_gone"
    if st.get("attempt") != record.get("attempt"):
        return "superseded"
    status = st.get(_STATUS)
    if status in _LIVE_STEP or (status == "pending" and st.get("resume")):
        return None
    return f"step_{status}"


#: The core said "try again shortly" to a cancel: a try like an unreachable core, not final.
_REFUSED_UNAVAILABLE = "refused:unavailable"


def _cancel_done(record: Mapping[str, Any]) -> bool:
    """Already cancelled, refused for good, or out of tries."""
    if record.get("cancel_sent_at") or record.get("cancel_refused"):
        return True
    return (record.get(_TRIES) or 0) >= CANCEL_ATTEMPTS


def cancel_ended_runs(
    store: Any,
    adapters: Adapters,
    machine: str,
    *,
    clock: Callable[[], datetime] | None = None,
    budget_s: float | None = None,
) -> int:
    """Cancel the run of every open record of ``machine`` whose step attempt is over, for at
    most the stage's budget; answer how many cancels the core accepted. Run ids come from
    these records only (c33)."""
    now = _iso((clock or (lambda: datetime.now(UTC)))())
    budget_s = STAGE_BUDGET_S if budget_s is None else budget_s
    sent = 0
    for record in _in_turn("cancel", machine, rr.list_open(store, machine), budget_s):
        try:
            sent += 1 if _cancel_one(store, adapters, record, now) else 0
        except _HOOK_ERRORS as exc:
            _log_failure("cancel", record, exc)
    return sent


def _cancel_one(store: Any, adapters: Adapters, record: Mapping[str, Any], now: str) -> bool:
    if _cancel_done(record):
        return False
    reason = attempt_over(store, record)
    if reason is None:
        return False
    adapter = adapters(record.get("actor"))
    if adapter is None:
        return False
    if not record.get(_AGENT_RUN_ID):
        rr.mark_terminal(store, record["id"], ABANDONED, only_without_run=True)
        log.warning(
            "run record %s has no run id and its step attempt is over (%s): closed; a run the "
            "core may hold for it ends by its own deadline",
            record["id"],
            reason,
        )
        return False
    outcome = adapter.cancel_run(
        record, reason=f"culture-rules: the step attempt is over ({reason})"
    )
    _note_cancel(store, record, reason, outcome, now)
    return outcome in (SENT, SENT_WITHOUT_TOKEN)


def _note_cancel(
    store: Any, record: Mapping[str, Any], reason: str, outcome: str, now: str
) -> None:
    """Record the try on the record (never the token): sent, refused for good, or a try."""
    tries = (record.get(_TRIES) or 0) + 1
    changes: dict[str, Any] = {_TRIES: tries, "cancel_reason": reason}
    if outcome in (SENT, SENT_WITHOUT_TOKEN):
        changes["cancel_sent_at"] = now
        changes["cancel_without_token"] = outcome == SENT_WITHOUT_TOKEN
    elif outcome.startswith("refused:") and outcome != _REFUSED_UNAVAILABLE:
        changes["cancel_refused"] = outcome.split(":", 1)[1]
        log.warning("the core refused to cancel run %s (%s)", record[_AGENT_RUN_ID], outcome)
    elif tries >= CANCEL_ATTEMPTS:
        log.warning(
            "run %s not cancelled after %d tries (%s): it ends by its own deadline",
            record[_AGENT_RUN_ID],
            tries,
            outcome,
        )
    store.update_if(rr.AGENT_RUN_RECORDS, record["id"], {_STATUS: record[_STATUS]}, changes)


# -------------------------------------------------------------------- the token files


def token_stores(adapters: Adapters, actor_ids: Iterable[Any]) -> list[RunTokenStore]:
    """The token stores of the actors among ``actor_ids`` this node may act for; an actor
    whose adapter cannot be built is skipped (logged)."""
    found: list[RunTokenStore] = []
    for actor_id in actor_ids:
        try:
            adapter = adapters(actor_id)
        except _HOOK_ERRORS as exc:
            log.warning("actor %s: no adapter (%s: %s)", actor_id, type(exc).__name__, exc)
            continue
        if adapter is not None:
            found.append(adapter.tokens)
    return found


def _open_records(store: Any) -> list[Mapping[str, Any]]:
    found: list[Mapping[str, Any]] = []
    for status in (rr.SUBMITTING, rr.SUBMITTED):
        found.extend(store.find(rr.AGENT_RUN_RECORDS, {_STATUS: status}))
    return found


def sweep_token_files(
    store: Any,
    token_stores: Iterable[RunTokenStore],
    machine: str,
    *,
    grace_s: float = TOKEN_SWEEP_GRACE_S,
    now: Callable[[], float] = time.time,
) -> int:
    """Remove token files no open record names, older than ``grace_s``, from the token
    directories of ``machine``; answer how many.

    Such a file belongs to a run whose record is terminal (its removal failed then) or to a
    record that never got the run id; a left-over temporary file of a save is one too.
    Nothing is removed while an open record *of this machine* has no run id yet: its submit
    may have kept a token the record does not name yet (the step's repeat sets it). A token
    file is saved only by a submit made on the record's own machine (a repeat on another
    machine submits nothing), so another machine's open record never holds this machine's
    sweep back; a run id any open record names is still never swept.
    """
    records = _open_records(store)
    if any(r.get("machine") == machine and not r.get(_AGENT_RUN_ID) for r in records):
        return 0
    named = {r[_AGENT_RUN_ID] for r in records if r.get(_AGENT_RUN_ID)}
    cutoff = now() - grace_s
    directories = {Path(t.directory) for t in token_stores}
    return sum(_sweep_directory(d, named, cutoff) for d in directories)


def _sweep_directory(directory: Path, named: set[str], cutoff: float) -> int:
    try:
        entries = list(os.scandir(directory))
    except FileNotFoundError:
        return 0
    removed = 0
    for entry in entries:
        if entry.name in named or not entry.is_file(follow_symlinks=False):
            continue
        if entry.stat(follow_symlinks=False).st_mtime > cutoff:
            continue
        try:
            os.unlink(entry.path)
        except FileNotFoundError:
            continue
        removed += 1
        log.info("removed the token file %s: no open run record names it", entry.name)
    return removed
