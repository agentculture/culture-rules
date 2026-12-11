"""Pure mapping rules for the culture-agents run actor (spec claims c36, c15, c12, c31, c32).

Functions over plain values only: no store, no socket, no file system and no clock read
(``now`` is an argument). The actor that dispatches a step to culture-agents' control API
calls these; they know nothing of how it talks to the core.

What the rules are:

* the **task** is the step's instruction followed by its other inputs as one JSON block, in
  the layout the cultureagent bridge uses (:func:`build_task`); a task over the contract's
  :data:`TEXT_LIMIT` characters is refused, never cut;
* the **repository** is a clone URL mapped to a checkout on the core's machine through a map
  the stored actor holds (:func:`checkout_for`); an exact match, a URL with no entry is
  refused;
* a step cannot choose :data:`REFUSED_SETTINGS`; those are the core's operator
  configuration, so a step that sets one is refused, not ignored
  (:func:`check_no_settings`);
* the **run's deadline** is the step's less :data:`DEADLINE_MARGIN_S` seconds, so the run's
  terminal state can reach the step before the step times out (:func:`run_deadline`);
* each **terminal state** gives a step result (:func:`map_run_result`) and each **refusal
  code** an outcome (:func:`map_submit_error`, :func:`map_wait_error`).

Refusals before a submit raise :class:`StepRefusal`; its message is the step's failure
message. Results are the actor port's :class:`~culture_rules.engine.actorport.InvocationResult`
(plain data): ``completed``, ``failed`` (``retryable`` says whether the step's retry policy
may run again) or ``blocked`` (the executor asks again later without using an attempt). A
mapping that says "no change" returns ``None``: the step keeps waiting and nothing is
recorded. Standard library only.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

from culture_rules.engine.actorport import InvocationResult

__all__ = [
    "BOUND_INPUTS_HEADER",
    "DEADLINE_MARGIN_S",
    "REFUSED_SETTINGS",
    "SUBMIT_BLOCKED",
    "SUBMIT_FAILED",
    "TEXT_LIMIT",
    "StepRefusal",
    "build_task",
    "check_no_settings",
    "checkout_for",
    "core_unreachable",
    "deadline_text",
    "map_run_result",
    "map_submit_error",
    "map_wait_error",
    "run_deadline",
    "unknown_outcome",
]

TEXT_LIMIT = 100000
"""The contract's ``text`` limit (``contract/common.json``), in characters."""
DEADLINE_MARGIN_S = 60
"""Seconds the run's deadline is set before the step's own (c32)."""
REFUSED_SETTINGS = ("model", "sandbox", "mode", "working_path")
"""Step settings the core's operator configuration owns (c15); a step that sets one is refused."""
INSTRUCTION_KEYS = ("instruction", "prompt", "task", "text")
"""Input names the instruction is read from, first non-empty string wins (as the bridge actor)."""
BOUND_INPUTS_HEADER = "\n\n## Bound inputs (engine-resolved, verbatim)\n"
"""What the bridge puts between the instruction and the JSON block."""
_CORE_INPUTS = frozenset(
    {"instruction", "repo", "head_branch", "head_sha", "model", "async", "working_path"}
)
"""The keys a bridge reads itself (cultureagent ``CORE_INPUT_KEYS``): never in the JSON block."""
_ACTIVE_STATES = frozenset({"queued", "running", "cancelling"})
_RUN_ID = "run_id"
_COMPLETED_STATE = "succeeded"
_UNKNOWN_STATE = "unknown"
# state -> may the step's retry policy run it again (c12: only unknown is gated by the
# idempotent mark; a cancelled run was stopped on purpose and an unanswered one passed the
# time its operator had, so neither is retried blindly)
_FAILED_STATES = {"failed": True, "timed_out": True, "cancelled": False, "unanswered": False}

SUBMIT_BLOCKED = frozenset({"limit_reached", "admission_held", "unavailable"})
"""Codes that leave the step blocked, without using an attempt (c31). ``admission_held`` is
the remote submit's hold (nothing queued, retryable): a hold like ``limit_reached``."""
SUBMIT_FAILED = frozenset(
    {
        "denied",
        "invalid",
        "unsupported",
        "not_found",
        "incompatible_version",
        "conflict",
        "internal",
    }
)
"""Codes that fail the step, not retried, with the code in the message (c31). ``conflict`` and
``internal`` are not named by c31; both are ``retryable: false`` in the contract."""
_WAIT_NO_CHANGE = SUBMIT_BLOCKED
_DETAIL_FIELDS = (
    (_RUN_ID, "run"),
    ("field", "field"),
    ("capability", "capability"),
    ("client_api_version", "client API"),
    ("server_api_version", "server API"),
)


class StepRefusal(ValueError):
    """The step is refused before any submit; the message is the step's failure message."""


def _instruction(inputs: Mapping[str, Any]) -> tuple[str | None, str | None]:
    for name in INSTRUCTION_KEYS:
        value = inputs.get(name)
        if isinstance(value, str) and value.strip():
            return name, value
    return None, None


def build_task(inputs: Mapping[str, Any]) -> str:
    """The run's task: the instruction, then the other inputs as one JSON block.

    The layout is the bridge's (cultureagent ``bridges/core/server.py``, ``_build_prompt``):
    the instruction, :data:`BOUND_INPUTS_HEADER`, then ``json.dumps(extras, indent=2,
    ensure_ascii=False)``. The extras are every input with a value that the bridge does not
    read itself (not ``instruction``, ``repo``, ``head_branch``, ``head_sha``, ``model``,
    ``async`` or ``working_path``); an alias such as ``prompt`` that carried the instruction
    stays among them, as it does for the bridge. The bridge's result contract is not part of
    it. With no extras the task is the instruction alone. Raises :class:`StepRefusal` when
    there is no instruction or the task is over :data:`TEXT_LIMIT` characters (never cut).
    """
    _, instruction = _instruction(inputs)
    if instruction is None:
        raise StepRefusal("no instruction in the step input")
    extras = {k: v for k, v in inputs.items() if v is not None and k not in _CORE_INPUTS}
    task = instruction
    if extras:
        task += BOUND_INPUTS_HEADER + json.dumps(extras, indent=2, ensure_ascii=False, default=str)
    if len(task) > TEXT_LIMIT:
        raise StepRefusal(
            f"the task is {len(task)} characters, over the {TEXT_LIMIT} the contract allows; "
            "nothing was submitted and the task is not cut"
        )
    return task


def checkout_for(repo: Any, checkouts: Any) -> str:
    """The checkout on the core's machine for the clone URL ``repo``.

    ``checkouts`` is the stored actor's map from clone URL to checkout path. The lookup is an
    exact string match, with no normalisation (a trailing slash or ``.git`` is a different
    URL). Raises :class:`StepRefusal` for a missing ``repo``, a map that is not one, or a URL
    with no entry (the message names the URL).
    """
    if not isinstance(repo, str) or not repo:
        raise StepRefusal("repo is required: the clone URL of the repository to work on")
    if not isinstance(checkouts, Mapping):
        raise StepRefusal("the actor has no checkouts map from clone URL to checkout")
    path = checkouts.get(repo)
    if not isinstance(path, str) or not path:
        raise StepRefusal(f"no checkout is configured for the clone URL {repo!r}")
    return path


def check_no_settings(inputs: Mapping[str, Any], config: Mapping[str, Any]) -> None:
    """Refuse a step that sets one of :data:`REFUSED_SETTINGS` (on its input or its config).

    A value of ``None`` is not set. The message names the field.
    """
    for name in REFUSED_SETTINGS:
        if inputs.get(name) is not None or config.get(name) is not None:
            raise StepRefusal(
                f"{name} cannot be set on a step of this actor: it is the core's operator "
                "configuration"
            )


def run_deadline(step_deadline: datetime, now: datetime) -> datetime:
    """The run's deadline: ``step_deadline`` less :data:`DEADLINE_MARGIN_S` seconds.

    Both moments must carry a time zone (``ValueError`` otherwise). A step with less than the
    margin left is refused with :class:`StepRefusal`, before any submit.
    """
    for moment in (step_deadline, now):
        if moment.tzinfo is None or moment.utcoffset() is None:
            raise ValueError("deadlines must carry a timezone")
    margin = timedelta(seconds=DEADLINE_MARGIN_S)
    if step_deadline - now < margin:
        raise StepRefusal(
            f"the step has less than {DEADLINE_MARGIN_S} seconds left; a run needs that margin "
            "to reach its end before the step times out"
        )
    return step_deadline - margin


def deadline_text(moment: datetime) -> str:
    """``moment`` as UTC RFC 3339 in whole seconds (rounded down), as the contract's date-time."""
    utc = moment.astimezone(timezone.utc).replace(microsecond=0)
    return utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def _describe_failed(state: str, run_id: Any, result: Mapping[str, Any]) -> str:
    error = result.get("error")
    detail = error.get("message") if isinstance(error, Mapping) else None
    text = f"{state}: run {run_id} ended {state}"
    return f"{text}: {detail}" if detail else text


def map_run_result(
    result: Mapping[str, Any], *, require_commit: bool = False, idempotent: bool = False
) -> InvocationResult | None:
    """The step's result for a run's ``run_result`` (or run) body, by its state.

    * ``succeeded`` completes with the outputs ``run_id``, ``state``, ``final_message`` (the
      result's own, ``None`` when it has none; never the summary), ``branch`` and ``commits``
      (the commit ids). With ``require_commit`` a run with no commit fails, not retried.
    * ``failed`` and ``timed_out`` fail the step (retryable by its policy); ``cancelled`` and
      ``unanswered`` fail it, not retried.
    * ``unknown`` fails the step, retryable only when ``idempotent``.
    * an active state (``queued``, ``running``, ``cancelling``) returns ``None``.

    Any other state raises ``ValueError``, and so does a succeeded result whose ``commits``
    is not a list of commit ids (nothing is passed on as a commit that is not one).
    """
    state, run_id = result.get("state"), result.get(_RUN_ID)
    if state in _ACTIVE_STATES:
        return None
    if state == _COMPLETED_STATE:
        return _succeeded(result, require_commit)
    if state == _UNKNOWN_STATE:
        return unknown_outcome(
            f"unknown: run {run_id} ended in a state the core could not establish; "
            "its outcome is not assumed",
            idempotent=idempotent,
        )
    if state in _FAILED_STATES:
        return InvocationResult.failed(
            _describe_failed(str(state), run_id, result), retryable=_FAILED_STATES[state]
        )
    raise ValueError(f"unrecognised run state {state!r}")


def unknown_outcome(text: str, *, idempotent: bool) -> InvocationResult:
    """The step's failure for an outcome culture-rules cannot know (c12): a run that ended
    ``unknown``, or a step attempt that ended while a submit may have reached the core and no
    answer named its run. Retryable only when the step is declared idempotent
    (``config.idempotent: true``): a retry may then run the work twice, which the step said is
    safe; otherwise the step fails and nothing runs again."""
    return InvocationResult.failed(text, retryable=idempotent)


def _succeeded(result: Mapping[str, Any], require_commit: bool) -> InvocationResult:
    commits = result.get("commits")
    if commits is None:
        commits = []
    if not isinstance(commits, list) or not all(isinstance(c, str) and c for c in commits):
        raise ValueError("the result's commits are not a list of commit ids")
    if require_commit and not commits:
        return InvocationResult.failed(
            f"no_commit: run {result.get('run_id')} succeeded but left no commit "
            "and the step requires one",
            retryable=False,
        )
    return InvocationResult.completed(
        {
            _RUN_ID: result.get(_RUN_ID),
            "state": _COMPLETED_STATE,
            "final_message": result.get("final_message"),
            "branch": result.get("branch"),
            "commits": list(commits),
        }
    )


def _error_parts(body: Any) -> tuple[str, str, Mapping[str, Any]]:
    error = body.get("error") if isinstance(body, Mapping) else None
    if not isinstance(error, Mapping):
        return "unrecognised", "the core answered with something that is not an error body", {}
    return str(error.get("code")), str(error.get("message") or ""), error


def _error_text(code: str, message: str, error: Mapping[str, Any]) -> str:
    details = [f"{label} {error[key]}" for key, label in _DETAIL_FIELDS if key in error]
    text = f"{code}: {message}"
    return f"{text} ({', '.join(details)})" if details else text


def map_submit_error(body: Any) -> InvocationResult:
    """The step's outcome for the core's error body on a submit (the fixed table of c31).

    ``limit_reached``, ``admission_held`` and ``unavailable`` give ``blocked`` (no attempt is
    used); ``denied``, ``invalid``, ``unsupported``, ``not_found``, ``incompatible_version``,
    ``conflict`` and ``internal`` give ``failed``, not retried, with the code first in the
    message; so does any code or body not in the contract.
    """
    code, message, error = _error_parts(body)
    text = _error_text(code, message, error)
    if code in SUBMIT_BLOCKED:
        return InvocationResult.blocked(text)
    return InvocationResult.failed(text, retryable=False)


def core_unreachable() -> InvocationResult:
    """A submit the core did not answer: the step is blocked, no attempt used (c31)."""
    return InvocationResult.blocked("the core did not answer; the step waits and asks again")


def map_wait_error(body: Any) -> InvocationResult | None:
    """The step's outcome for the core's error body while a step waits on a run.

    ``None`` (also for a core or store that did not answer at all, passed as ``None``) means
    nothing changes until the step's own deadline and no state is invented. ``not_found``
    (the run's directory was removed) and every other refusal fail the step, not retried.
    """
    if body is None:
        return None
    code, message, error = _error_parts(body)
    if code in _WAIT_NO_CHANGE:
        return None
    return InvocationResult.failed(_error_text(code, message, error), retryable=False)
