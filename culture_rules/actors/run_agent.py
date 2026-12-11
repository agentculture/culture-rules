"""The agent actor that runs a step as a culture-agents run (spec c2, c4, c13, c30, c32).

:class:`RunAgentActor` plugs into the :class:`~culture_rules.engine.actorport.ActorPort` seam
beside the bridge actor: ``invoke`` submits a run to culture-agents' control API and answers
``accepted`` (never ``completed``); the run's terminal state reaches the step later, through
:func:`deliver_record` (the node's wait hook calls it for each open record each cycle) and
``Executor.deliver``. culture-rules never owns the agent's session: the run is a run of the
control plane, listed, watched and cancelled there.

What one ``invoke`` does, in order:

1. Checks the step (no core round trip): a step that sets one of the core's own settings, a
   clone URL with no checkout, a commit that is not a full commit id, a task with no
   instruction or over the contract's limit, or less than ``DEADLINE_MARGIN_S`` seconds left
   is refused (``failed``, not retried) before any submit.
2. Writes the record of the attempt (:mod:`culture_rules.actors.run_records`), then the
   submit's run deadline and the step's flags onto it, before the submit.
3. Submits with an idempotency key from the workflow run, the step and the attempt
   (:func:`submit_key`), a caller reference naming the three, the run deadline and the base
   commit. A repeated invoke of the same attempt sends the identical request (the deadline is
   read back from the record), so the core takes effect once and replays the first run.
4. Keeps the run token in the node's token file, then sets the run id on the record.

The caller is one agent principal for the node (decision H): ``{"kind": "agent", "id":
caller}``. The core's allow-list is the authority; this actor authorizes nothing itself.

Why ``supports_idempotency_key`` is true: every outcome the actor cannot know (the core did
not answer, every keyed retry of the client lost its answer) is answered ``blocked``, never
raised, so the executor asks again with the *same* attempt and the same key and the core
replays the first run; a node that died inside ``invoke`` resumes the step with the same
attempt too. A test repeats a submit whose answer was lost and finds one run in the core and
one step advance (``tests/actors/test_run_agent.py``).

Limits a user of this actor must know:

* **A lost token is lost.** The core returns a run's token once, in the first answer to the
  submit; a replay never carries it. When the first answer never arrived (every keyed retry
  lost it and the node asked again later, or the node died before it could write the file),
  the run is found again by its key but its token is not: :func:`cancel_record` then cancels
  as the socket's owner, without the token (``without_token``, spec c5), which the core
  accepts only on its own control socket and records as made without the token, and answers
  :data:`SENT_WITHOUT_TOKEN`. The run id always comes from the node's own record (c33).
* A store write of the run id that fails after the core created the run leaves the step
  blocked: the same attempt asks again with the same key and the core replays the run. A
  store error before the submit is raised with nothing submitted.
* A run's reads and its cancel go to the socket its submit went to (kept on the record),
  whatever the actor's document names later.
* The commit a step names must already be in the mapped checkout: nothing fetches it.
* A run's ``failed`` or ``timed_out`` reaches the step as a failure whose message carries the
  run's branch and commit ids; a failed step keeps no outputs.

The token never goes into the store, a log line, an exception message or the step's output.
Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from os import PathLike
from typing import Any

from culture_rules.actors import run_records as rr
from culture_rules.actors.agents_client import (
    BadAnswer,
    ClientError,
    ControlClient,
    CoreRefused,
    CoreUnavailable,
    IncompatibleVersion,
)
from culture_rules.actors.run_mapping import (
    SUBMIT_BLOCKED,
    StepRefusal,
    build_task,
    check_no_settings,
    checkout_for,
    core_unreachable,
    deadline_text,
    map_run_result,
    map_submit_error,
    map_wait_error,
    run_deadline,
)
from culture_rules.actors.run_tokens import RunTokenError, RunTokenStore, default_state_dir
from culture_rules.engine.actorport import FAILED, InvocationContext, InvocationResult
from culture_rules.store.port import StoreError

__all__ = [
    "CALLER_REF_SCHEME",
    "MAX_RETRY_PAUSE_S",
    "NO_RUN",
    "SENT",
    "SENT_WITHOUT_TOKEN",
    "UNREACHABLE",
    "BoundedControlClient",
    "Outcome",
    "RunAgentActor",
    "cancel_key",
    "cancel_record",
    "close_record",
    "deliver_record",
    "executor_key",
    "read_outcome",
    "settle_record",
    "submit_key",
]

log = logging.getLogger(__name__)

CALLER_REF_SCHEME = "culture-rules"
"""The caller reference's ``scheme``; its values are ``workflow_run``, ``step``, ``attempt``."""
KEY_PREFIX = "culture-rules."
MAX_RETRY_PAUSE_S = 2.0
"""The longest the client waits between keyed attempts, whatever ``retry_after_ms`` says."""
REQUIRE_COMMIT = "require_commit"
"""Step-config flag, as the bridge actor's: a succeeded run with no commit fails the step."""
IDEMPOTENT = "idempotent"
"""Step-config mark (``config.idempotent: true``): an ``unknown`` run may be retried."""
BASE_COMMIT_FIELD = "/base_commit"
CALLER_REF_VALUE_LIMIT = 256
NOT_SUBMITTED = "not_submitted"
"""The terminal state of a record whose submit the core refused (no run exists)."""

SENT, NO_RUN, UNREACHABLE = "sent", "no_run", "unreachable"
SENT_WITHOUT_TOKEN = "sent_without_token"  # nosec B105 - an outcome name, not a secret
"""What :func:`cancel_record` did: asked the core with the kept token; no run to cancel; the
core did not answer (ask again); asked the core as the socket's owner, no token being kept."""

_SHA = re.compile(r"^[0-9a-f]{40}$")
_REPO, _HEAD_SHA = "repo", "head_sha"
_STEP_KEY, _DEADLINE = "step_key", "deadline"
_SOCKET = "socket"
"""The record field naming the control socket the attempt's submit went to."""
_AGENT_RUN_ID = "agent_run_id"
_KEEP_DEADLINE = frozenset({"unavailable"})
"""Blocked submits whose key may be on record at the core: the repeat keeps the same body."""


def _digest(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(list(parts)).encode("utf-8")).hexdigest()


def submit_key(run_id: str, step_id: str, attempt: int) -> str:
    """The submit's idempotency key: stable for one workflow run, step and attempt.

    Inside the contract's ``^[A-Za-z0-9._:-]{1,128}$`` (82 characters for attempt 1).
    """
    return f"{KEY_PREFIX}{_digest(run_id, step_id, attempt)}.{attempt}"


def cancel_key(record: Mapping[str, Any]) -> str:
    """The cancel's idempotency key for one record: a repeated cancel takes effect once."""
    return f"{KEY_PREFIX}cancel.{_digest(record.get('id'), record.get(_AGENT_RUN_ID))}"


def executor_key(record: Mapping[str, Any]) -> str:
    """The executor's idempotency key of the record's step, for ``Executor.deliver``."""
    key = record.get(_STEP_KEY)
    if isinstance(key, str) and key:
        return key
    from culture_rules.engine.claims import idempotency_key  # noqa: PLC0415

    return idempotency_key(record["run_id"], record["step_id"])


def _caller_ref(context: InvocationContext) -> dict[str, Any]:
    values = {
        "workflow_run": context.run_id,
        "step": context.step_id,
        "attempt": str(context.attempt),
    }
    for name, value in values.items():
        if not value or len(value) > CALLER_REF_VALUE_LIMIT:
            raise StepRefusal(
                f"the {name} id does not fit the caller reference "
                f"(1 to {CALLER_REF_VALUE_LIMIT} characters)"
            )
    return {"scheme": CALLER_REF_SCHEME, "values": values}


def _error_body(code: str, message: str, detail: Mapping[str, Any] | None = None) -> dict:
    return {"error": {"code": code, "message": message, **(detail or {})}}


def _refusal_body(exc: CoreRefused) -> dict:
    return _error_body(exc.code, exc.message, exc.detail)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class BoundedControlClient(ControlClient):
    """The cited client with the wait between keyed attempts capped at
    :data:`MAX_RETRY_PAUSE_S`, so a core's long ``retry_after_ms`` cannot hold a node cycle.
    Otherwise the cited ``post_keyed`` unchanged: the identical body and key."""

    def _retry_wait(self, exc: ClientError, key: str, *, last: bool) -> float:
        return max(0.0, min(super()._retry_wait(exc, key, last=last), MAX_RETRY_PAUSE_S))


@dataclass(frozen=True)
class _Plan:
    """What one attempt submits, worked out before any submit."""

    checkout: str
    base_commit: str
    task: str
    caller_ref: dict[str, Any]
    require_commit: bool
    idempotent: bool


@dataclass(frozen=True)
class Outcome:
    """What a read of a record's run found: the step's result and the record's final state."""

    result: InvocationResult
    state: str


class RunAgentActor:
    """ActorPort submitting a step as a culture-agents run; completes via the wait hook."""

    supports_idempotency_key = True  # see the module docstring and its test

    def __init__(
        self,
        store: Any,
        *,
        agent_id: str,
        harness: str,
        checkouts: Mapping[str, str],
        caller: str,
        actor_id: str | None = None,
        socket_path: str | None = None,
        state_dir: str | PathLike[str] | None = None,
        client: ControlClient | None = None,
        tokens: RunTokenStore | None = None,
        clock: Callable[[], datetime] | None = None,
        request_timeout: float = 10.0,
    ) -> None:
        self._store = store
        self.agent_id = agent_id
        self.harness = harness
        self.checkouts = dict(checkouts or {})
        self.actor_id = actor_id
        self._caller = {"kind": "agent", "id": caller}
        self._timeout = request_timeout
        self.client = client or BoundedControlClient(
            self._caller, path=socket_path, timeout=request_timeout
        )
        self._socket = getattr(self.client, "path", None)
        self._others: dict[str, ControlClient] = {}
        self.tokens = tokens or RunTokenStore(state_dir or default_state_dir())
        self._clock = clock or _utcnow

    # ---------------------------------------------------------------- invoke

    def invoke(
        self,
        input: Mapping[str, Any],
        idempotency_key: str,
        deadline: datetime,
        *,
        context: InvocationContext,
    ) -> InvocationResult:
        try:
            plan = self._plan(input, context)
        except StepRefusal as exc:
            return InvocationResult.failed(str(exc), retryable=False)
        rec_id = rr.record_id(context.run_id, context.step_id, context.attempt)
        rec = rr.get_record(self._store, rec_id)
        if rec is not None and rec.get(_AGENT_RUN_ID):
            return InvocationResult.accepted()  # submitted already: the wait hook delivers
        try:
            sent_deadline = self._run_deadline(rec, deadline)
        except StepRefusal as exc:  # refused before a submit (a first try writes no record)
            return InvocationResult.failed(str(exc), retryable=False)
        rec = rr.write_record(
            self._store,
            run_id=context.run_id,
            step_id=context.step_id,
            attempt=context.attempt,
            actor=self.actor_id or context.actor or "unnamed",
            machine=context.host,
        )
        if rec.get(_AGENT_RUN_ID):
            return InvocationResult.accepted()
        self._remember(rec, plan, idempotency_key, sent_deadline)
        return self._submit(rec, plan, sent_deadline, context)

    def _plan(self, input: Mapping[str, Any], context: InvocationContext) -> _Plan:
        config = context.config or {}
        check_no_settings(input, config)
        require = config.get(REQUIRE_COMMIT, False)
        if not isinstance(require, bool):
            raise StepRefusal(f"bad_config: {REQUIRE_COMMIT} must be true or false")
        checkout = checkout_for(_address(input, config, _REPO), self.checkouts)
        sha = _address(input, config, _HEAD_SHA)
        if not isinstance(sha, str) or not _SHA.match(sha.lower()):
            raise StepRefusal(f"{_HEAD_SHA} must be a full 40-character commit id, got {sha!r}")
        return _Plan(
            checkout=checkout,
            base_commit=sha.lower(),
            task=build_task(input),
            caller_ref=_caller_ref(context),
            require_commit=require,
            idempotent=config.get(IDEMPOTENT) is True,
        )

    def _run_deadline(self, rec: Mapping[str, Any] | None, step_deadline: datetime) -> str:
        """The run deadline to send: the one this attempt sent first (a repeat must send the
        identical request), else the step's deadline less the margin. Refused before a
        submit when the step has less than the margin left, or the first one has passed."""
        stored = rec.get(_DEADLINE) if rec is not None else None
        if not isinstance(stored, str):
            return deadline_text(run_deadline(step_deadline, self._clock()))
        if datetime.fromisoformat(stored) <= self._clock():
            raise StepRefusal(
                f"the run deadline this attempt first sent ({stored}) has passed; "
                "nothing was submitted again"
            )
        return stored

    def _remember(
        self, rec: Mapping[str, Any], plan: _Plan, step_key: str, sent_deadline: str
    ) -> None:
        """Put what a repeat and the wait hook need on the record, before the submit."""
        changes = {
            _STEP_KEY: step_key,
            _DEADLINE: sent_deadline,
            _SOCKET: self._socket,
            "checkout": plan.checkout,
            "base_commit": plan.base_commit,
            REQUIRE_COMMIT: plan.require_commit,
            IDEMPOTENT: plan.idempotent,
        }
        if all(rec.get(k) == v for k, v in changes.items()):
            return
        self._store.update_if(rr.AGENT_RUN_RECORDS, rec["id"], {_AGENT_RUN_ID: None}, changes)

    def _submit(
        self, rec: Mapping[str, Any], plan: _Plan, sent_deadline: str, context: InvocationContext
    ) -> InvocationResult:
        try:
            done = self.client.submit(
                self.agent_id,
                self.harness,
                plan.checkout,
                plan.task,
                base_commit=plan.base_commit,
                deadline=sent_deadline,
                idempotency_key=submit_key(context.run_id, context.step_id, context.attempt),
                caller_ref=plan.caller_ref,
            )
        except CoreUnavailable as exc:
            if exc.idempotency_key is None:
                # the version check failed before any submit was sent: nothing is on record
                # at the core under the key, so the repeat may send a new deadline
                self._store.update_if(
                    rr.AGENT_RUN_RECORDS, rec["id"], {_AGENT_RUN_ID: None}, {_DEADLINE: None}
                )
            return core_unreachable()  # the outcome is unknown: ask again with the same key
        except CoreRefused as exc:
            return self._refused(rec, plan, exc)
        except IncompatibleVersion as exc:
            return self._not_submitted(rec, map_submit_error(_error_body(_INCOMPATIBLE, str(exc))))
        except BadAnswer:
            return self._not_submitted(rec, map_submit_error(None))
        run_id = done.run.get("id")
        if not isinstance(run_id, str) or not run_id:
            return self._not_submitted(rec, map_submit_error(None))
        # The token file first, then the run id: a node that dies between the two leaves a
        # record with no run id, so the step's repeat of this attempt replays the key, finds
        # the same run and sets its id, and the token is already kept. The other order would
        # leave a record naming the run and the token gone for good (a replay never has one).
        if done.run_token:
            self._keep_token(run_id, done.run_token)
        try:
            rr.set_agent_run_id(self._store, rec["id"], run_id)
        except StoreError as exc:
            # the core holds the run and the record does not name it yet. Blocked, not an
            # error: the step asks again as the same attempt with the same key, the core
            # replays the run and its id is set then. An error would start a new attempt
            # with a new key, and a second run beside the first.
            log.warning(
                "run %s was accepted but its id could not be stored (%s); the step asks again",
                run_id,
                type(exc).__name__,
            )
            return InvocationResult.blocked(
                "the run was accepted but the store did not record its id; the step asks again"
            )
        return InvocationResult.accepted()

    def _keep_token(self, run_id: str, token: str) -> None:
        try:
            self.tokens.save(run_id, token)
        except (RunTokenError, OSError) as exc:
            # never the token itself: the run id and the kind of failure only
            log.warning(
                "the token of run %s could not be kept (%s); only the core's operator can "
                "cancel it",
                run_id,
                type(exc).__name__,
            )

    def _refused(self, rec: Mapping[str, Any], plan: _Plan, exc: CoreRefused) -> InvocationResult:
        if exc.code == "invalid" and exc.detail.get("field") == BASE_COMMIT_FIELD:
            return self._not_submitted(
                rec,
                InvocationResult.failed(
                    f"base_commit_missing: the commit {plan.base_commit} is not in the "
                    f"checkout {plan.checkout}; nothing fetches it and no run was created",
                    retryable=False,
                ),
            )
        result = map_submit_error(_refusal_body(exc))
        held = exc.detail.get("run_id")
        if exc.code == "conflict" and isinstance(held, str) and held:
            # the key already made a run from another request (an answer was lost, then the
            # actor or the inputs changed). The step fails as the table says, but the record
            # names the run, so the cancel hook stops it; closing the record here would
            # leave it running with nothing tracking it.
            try:
                rr.set_agent_run_id(self._store, rec["id"], held)
            except rr.RunRecordError:
                return self._not_submitted(rec, result)
            return result
        if result.outcome == FAILED:
            return self._not_submitted(rec, result)
        if exc.code in SUBMIT_BLOCKED - _KEEP_DEADLINE:
            # nothing was recorded at the core under the key: the repeat may send a new deadline
            self._store.update_if(
                rr.AGENT_RUN_RECORDS, rec["id"], {_AGENT_RUN_ID: None}, {_DEADLINE: None}
            )
        return result

    def _not_submitted(self, rec: Mapping[str, Any], result: InvocationResult) -> InvocationResult:
        rr.mark_terminal(self._store, rec["id"], NOT_SUBMITTED)
        return result

    # ------------------------------------------------------- for the node hooks

    def client_for(self, record: Mapping[str, Any]) -> ControlClient:
        """The client for a record's run: on the socket the record's submit went to.

        An actor's ``socket_path`` can be edited while a run is open. The run's reads and
        its cancel (which carries the run's token) still go to the socket that accepted the
        run, never to the one the document names now.
        """
        socket = record.get(_SOCKET)
        if not isinstance(socket, str) or not socket or socket == self._socket:
            return self.client
        if socket not in self._others:
            self._others[socket] = BoundedControlClient(
                self._caller, path=socket, timeout=self._timeout
            )
        return self._others[socket]

    def close_over(self, record: Mapping[str, Any]) -> bool:
        """For a record whose step attempt is over: close it once its run is over, and
        deliver nothing (:func:`close_record`)."""
        return close_record(self._store, self.client_for(record), self.tokens, record)

    def poll(self, record: Mapping[str, Any]) -> Outcome | None:
        """:func:`read_outcome` with the record's client."""
        return read_outcome(self.client_for(record), record)

    def deliver(self, record: Mapping[str, Any], executor: Any) -> bool:
        """:func:`deliver_record` with this actor's store, the record's client and the
        token store."""
        return deliver_record(self._store, executor, self.client_for(record), self.tokens, record)

    def cancel_run(self, record: Mapping[str, Any], *, reason: str | None = None) -> str:
        """:func:`cancel_record` with the record's client and the token store."""
        return cancel_record(self.client_for(record), self.tokens, record, reason=reason)


_INCOMPATIBLE = "incompatible_version"


_REFUSED = "refused:"


def _refused_state(code: str) -> str:
    """A record's final state, or a cancel's answer, for a refusal by the core."""
    return f"{_REFUSED}{code}"


def _address(input: Mapping[str, Any], config: Mapping[str, Any], name: str) -> Any:
    """The step's ``repo`` or ``head_sha``: the input first, then the config (as the bridge
    actor), stripped."""
    value = input.get(name) or config.get(name)
    return value.strip() if isinstance(value, str) else value


# ------------------------------------------------------------ the wait and cancel paths


def _with_commits(result: InvocationResult, body: Mapping[str, Any]) -> InvocationResult:
    """A failed step keeps no outputs, so a run's branch and commits go into the message."""
    commits = [c for c in body.get("commits") or () if isinstance(c, str)]
    if result.outcome != FAILED or not commits:
        return result
    text = f"{result.error}; branch {body.get('branch')}, commits {', '.join(commits)}"
    return InvocationResult.failed(text, retryable=result.retryable)


def _wait_refusal(body: Any, state: str) -> Outcome | None:
    result = map_wait_error(body)
    return Outcome(result, state) if result is not None else None


def read_outcome(client: ControlClient, record: Mapping[str, Any]) -> Outcome | None:
    """Read the record's run from the core and map it; ``None`` when nothing changes.

    ``show`` first, then ``result`` once the run is terminal; the result maps by
    :func:`~culture_rules.actors.run_mapping.map_run_result` with the step's
    ``require_commit`` and idempotent mark kept on the record. A core that does not answer,
    or answers with something that is not the contract's, changes nothing (no state is
    invented); a refusal maps by ``map_wait_error``. A record with no run id yet (its submit
    has no answer) gives ``None``: the step's own repeat of the attempt settles it. Read only:
    nothing is written (:func:`deliver_record` settles after delivering).
    """
    run_id = record.get(_AGENT_RUN_ID)
    if not isinstance(run_id, str) or not run_id:
        return None
    try:
        if client.show(run_id).get("terminal") is not True:
            return None
        body = client.result(run_id)
    except (CoreUnavailable, BadAnswer):
        return None
    except CoreRefused as exc:
        return _wait_refusal(_refusal_body(exc), _refused_state(exc.code))
    except IncompatibleVersion as exc:
        return _wait_refusal(_error_body(_INCOMPATIBLE, str(exc)), _refused_state(_INCOMPATIBLE))
    try:
        result = map_run_result(
            body,
            require_commit=record.get(REQUIRE_COMMIT) is True,
            idempotent=record.get(IDEMPOTENT) is True,
        )
    except ValueError as exc:
        result = InvocationResult.failed(f"unrecognised: {exc}", retryable=False)
    if result is None:  # the result body named an active state: read again next cycle
        return None
    state = body.get("state")
    return Outcome(
        _with_commits(result, body), state if isinstance(state, str) and state else "unrecognised"
    )


def settle_record(store: Any, tokens: RunTokenStore, record: Mapping[str, Any], state: str) -> None:
    """Mark the record terminal with ``state`` and remove its run's token file."""
    rr.mark_terminal(store, record["id"], state)
    run_id = record.get(_AGENT_RUN_ID)
    if isinstance(run_id, str) and run_id:
        try:
            tokens.remove(run_id)
        except (RunTokenError, OSError) as exc:
            log.warning(
                "the token file of run %s could not be removed (%s)", run_id, type(exc).__name__
            )


def deliver_record(
    store: Any,
    executor: Any,
    client: ControlClient,
    tokens: RunTokenStore,
    record: Mapping[str, Any],
) -> bool:
    """Read one open record's run and, when it is over, deliver the step's result; True iff
    the delivery changed the run.

    Delivered first, settled after (:func:`settle_record`): a node that dies between the two
    reads the record again next cycle and delivers again, which changes nothing a second time
    (``Executor.deliver`` ignores a finished step); the other order could lose the result. The
    delivery names the record's attempt, so a newer attempt is never finished by it.
    """
    from culture_rules.node import completions  # the node layer; imported lazily

    outcome = read_outcome(client, record)
    if outcome is None:
        return False
    changed = completions.deliver(
        store, executor, executor_key(record), outcome.result, attempt=record["attempt"]
    )
    if not outcome.state.startswith(_REFUSED) or outcome.state == _refused_state("not_found"):
        settle_record(store, tokens, record, outcome.state)
    # Any other refusal of the read (denied, incompatible_version, ...) fails the step but
    # says nothing about the run, which may still be active: the record stays open, the
    # cancel hook asks the core to cancel it (the step's attempt is over now), and
    # :func:`close_record` closes it next cycle. ``not_found`` means the run is gone.
    return changed


def close_record(
    store: Any, client: ControlClient, tokens: RunTokenStore, record: Mapping[str, Any]
) -> bool:
    """Close a record whose step attempt is over, once its run is over; True iff closed.

    Nothing is delivered: the attempt ended some other way (it timed out, the step failed
    or was cancelled, a newer attempt runs), and a late result, above all the ``cancelled``
    of the node's own cancel, must not finish the step or use up its retries.
    """
    outcome = read_outcome(client, record)
    if outcome is None:
        return False
    settle_record(store, tokens, record, outcome.state)
    return True


def cancel_record(
    client: ControlClient,
    tokens: RunTokenStore,
    record: Mapping[str, Any],
    *,
    reason: str | None = None,
) -> str:
    """Ask the core to cancel the record's run with its kept token, or without it.

    With no usable token kept (none was, or its file is refused) the cancel is made as the
    socket's owner, ``without_token`` (spec c5): the core accepts it only on its own control
    socket, never for a run on another member, and records it as made without the token.
    The socket's owner could cancel any run that way, so the run id is the record's and comes
    from nowhere else (c33).

    Answers :data:`SENT` (the core accepted it), :data:`SENT_WITHOUT_TOKEN` (accepted, made
    without the token), ``refused:<code>`` (the core refused it, for example
    ``refused:conflict``), :data:`NO_RUN` or :data:`UNREACHABLE` (ask again). The cancel's key
    is stable per record, so a repeat takes effect once.
    """
    run_id = record.get(_AGENT_RUN_ID)
    if not isinstance(run_id, str) or not run_id:
        return NO_RUN
    try:
        token = tokens.read(run_id)
    except (RunTokenError, OSError, ValueError) as exc:
        # refused, unreadable or not text: never the content, only the kind of failure
        log.warning("the token file of run %s is not usable (%s)", run_id, type(exc).__name__)
        token = None
    if token is None:
        log.info("run %s has no kept token: cancelled as the socket's owner", run_id)
        authority: dict[str, Any] = {"without_token": True}  # nosec B105 - a flag
    else:
        authority = {"run_token": token}
    try:
        client.cancel(run_id, reason=reason, idempotency_key=cancel_key(record), **authority)
    except (CoreUnavailable, BadAnswer):
        return UNREACHABLE
    except CoreRefused as exc:
        return _refused_state(exc.code)
    except IncompatibleVersion:
        return _refused_state(_INCOMPATIBLE)
    return SENT if token is not None else SENT_WITHOUT_TOKEN
