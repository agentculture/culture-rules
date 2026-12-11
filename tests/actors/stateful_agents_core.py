"""A stateful culture-agents core for the run actor's tests, plugged into ``FakeAgentsCore``.

:class:`RunBook` keeps the runs it created, by idempotency key, the way the contract's README
says a core does: the same key with the same request replays the first run with no token, the
same key with a different request is ``conflict``, a ``base_commit`` the checkout lacks is
``invalid`` at ``/base_commit`` and creates nothing, a deadline that is not later than the
core's clock is ``invalid``, and a run whose deadline passes on the core's clock ends
``timed_out`` (keeping the commits it made). Every answer is built from the cited fixtures and
stays valid against the cited schemas. Tokens are made at run time. Standard library only.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import secrets
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any

from tests.actors.agents_contract import fixture

RUN_PREFIX = "thor-culture-agents.run.01JDQ5V7M2K8X9Y0Z1A2B3C"
_RUN_PATH = re.compile(r"^/v1/runs/([^/]+)$")
_RESULT_PATH = re.compile(r"^/v1/runs/([^/]+)/result$")
_CANCEL_PATH = re.compile(r"^/v1/runs/([^/]+)/cancel$")
_ERROR = "error"
_KEY = "idempotency_key"
_STATE = "state"
_DEADLINE = "deadline"
_RUN = "run"
_ACTION = "control-action"
_NOT_FOUND = "root.not-found"
TERMINAL = frozenset({"succeeded", "failed", "cancelled", "timed_out", "unknown", "unanswered"})


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _digest(body: dict[str, Any]) -> str:
    rest = {k: v for k, v in body.items() if k != _KEY}
    return hashlib.sha256(json.dumps(rest, sort_keys=True).encode("utf-8")).hexdigest()


def _error(name: str, **fields: Any) -> dict[str, Any]:
    body = copy.deepcopy(fixture(_ERROR, name))
    body[_ERROR].update(fields)
    return body


class RunBook:
    """The runs a core holds. ``clock`` is the core's clock (the test's)."""

    def __init__(self, clock: Callable[[], datetime], known_commits: Iterable[str] = ()) -> None:
        self.clock = clock
        self.known_commits = set(known_commits)
        self.runs: dict[str, dict[str, Any]] = {}
        self.results: dict[str, dict[str, Any]] = {}
        self.tokens: dict[str, str] = {}
        self.keys: dict[str, tuple[str, str]] = {}
        self.cancels: list[dict[str, Any]] = []
        #: Commits a run "made" while it ran; they stay on its branch when it times out.
        self.commits: dict[str, list[str]] = {}

    def __call__(self, method: str, path: str, body: Any) -> tuple[int, Any] | None:
        if method == "POST" and path == "/v1/runs":
            return self._submit(body)
        if method == "POST":
            match = _CANCEL_PATH.match(path)
            return self._cancel(match.group(1), body) if match else None
        match = _RESULT_PATH.match(path)
        if match:
            return self._result(match.group(1))
        match = _RUN_PATH.match(path)
        return self._show(match.group(1)) if match else None

    # -- submit ---------------------------------------------------------------------------

    def _submit(self, body: dict[str, Any]) -> tuple[int, Any]:
        deadline = body.get(_DEADLINE)
        if deadline is not None and datetime.fromisoformat(deadline) <= self.clock():
            return 400, _error(
                "root.invalid-with-field", message="deadline passed", field="/deadline"
            )
        key, digest = body.get(_KEY), _digest(body)
        if key in self.keys:
            first_digest, run_id = self.keys[key]
            if first_digest != digest:
                conflict = _error("root.conflict-idempotency-key", run_id=run_id)
                conflict[_ERROR][_KEY] = key
                conflict[_ERROR]["message"] = "idempotency key used with a different request"
                return 409, conflict
            replay = copy.deepcopy(fixture(_ACTION, "submit_response.replayed"))
            replay[_RUN] = self._view(run_id)
            return 201, replay
        base = body.get("base_commit")
        if base is not None and base not in self.known_commits:
            message = f"base_commit {base} is not in {body.get('repo')}"
            return 400, _error("root.invalid-with-field", message=message, field="/base_commit")
        run_id = f"{RUN_PREFIX}{len(self.runs):03d}"
        self.keys[key] = (digest, run_id)
        self.runs[run_id] = self._new_run(run_id, body)
        self.tokens[run_id] = secrets.token_urlsafe(32)
        answer = copy.deepcopy(fixture(_ACTION, "submit_response.queued"))
        answer[_RUN] = self._view(run_id)
        answer["run_token"] = self.tokens[run_id]
        return 201, answer

    def _new_run(self, run_id: str, body: dict[str, Any]) -> dict[str, Any]:
        run = copy.deepcopy(fixture(_RUN, "root.running-with-key-and-deadline"))
        now = _iso(self.clock())
        run.update(
            id=run_id,
            session_id=run_id.replace(".run.", ".ses."),
            agent_id=body["agent_id"],
            harness=body["harness"],
            repo=body["repo"],
            task=body["task"],
            idempotency_key=body.get(_KEY),
            deadline=body.get(_DEADLINE),
            state="queued",
            started_at=None,
            created_at=now,
            updated_at=now,
            cursor=1,
        )
        return run

    # -- reads ----------------------------------------------------------------------------

    def _view(self, run_id: str) -> dict[str, Any]:
        """The run as it is now, after the core's clock passed its deadline, if it did."""
        run = self.runs[run_id]
        deadline = run.get(_DEADLINE)
        if (
            run[_STATE] not in TERMINAL
            and deadline is not None
            and self.clock() >= datetime.fromisoformat(deadline)
        ):
            self.finish(run_id, "timed_out", commits=self.commits.get(run_id, []))
        return copy.deepcopy(run)

    def _show(self, run_id: str) -> tuple[int, Any]:
        if run_id not in self.runs:
            return 404, fixture(_ERROR, _NOT_FOUND)
        return 200, self._view(run_id)

    def _result(self, run_id: str) -> tuple[int, Any]:
        if run_id not in self.runs:
            return 404, fixture(_ERROR, _NOT_FOUND)
        if self._view(run_id)[_STATE] not in TERMINAL:
            return 409, _error("root.conflict", message="the run is not terminal")
        return 200, copy.deepcopy(self.results[run_id])

    def finish(
        self,
        run_id: str,
        state: str,
        *,
        commits: list[str] | None = None,
        final_message: str | None = None,
    ) -> None:
        """End a run (as its worker would)."""
        run = self.runs[run_id]
        now = _iso(self.clock())
        run.update(state=state, terminal=True, ended_at=now, updated_at=now, live_control=False)
        run["branch"] = f"runs/{run_id}"
        result = copy.deepcopy(fixture(_RUN, "run_result.succeeded"))
        result.update(
            run_id=run_id,
            state=state,
            branch=f"runs/{run_id}",
            commits=list(commits or []),
            ended_at=now,
            error=None,
        )
        if state == "failed":
            result[_ERROR] = {"code": "internal", "message": "harness exited", "retryable": False}
        if final_message is not None:
            result["final_message"] = final_message
        self.results[run_id] = result

    def set_running(self, run_id: str) -> None:
        self.runs[run_id][_STATE] = "running"

    # -- cancel ---------------------------------------------------------------------------

    def _cancel(self, run_id: str, body: dict[str, Any]) -> tuple[int, Any]:
        """A cancel with the run's token, or ``without_token: true`` (the socket's owner, which
        a client of this fake always is: it is the core's own socket). An accepted cancel ends
        a run that is not terminal yet ``cancelled``; a repeat is answered as the first was."""
        if run_id not in self.runs:
            return 404, fixture(_ERROR, _NOT_FOUND)
        owner = body.get("without_token") is True and "run_token" not in body
        if not owner and body.get("run_token") != self.tokens.get(run_id):
            return 403, fixture(_ERROR, "root.denied")
        self.cancels.append(body)
        if self._view(run_id)[_STATE] not in TERMINAL:
            self.finish(run_id, "cancelled", commits=self.commits.get(run_id, []))
        answer = copy.deepcopy(fixture(_ACTION, "accepted_response.cancel"))
        answer["action"]["run_id"] = run_id
        return 202, answer
