"""The control-API client, cited from culture-agents' reference client (standard library only).

CITED, NOT IMPORTED. Source repository: culture-agents (agentculture/culture-agents).
Source path: reference/python-client/control_client.py.
Source commit: 3cb3151 (on culture-agents' main, release 0.20.0).
When the cited text is refreshed, update the commit line above and ``source_commit`` in
``tests/fixtures/culture_agents_contract/SOURCE.json`` in the same change.
Contract version spoken: 4.2 (``CONTRACT_VERSION`` below; pinned by the fixtures beside the tests).

The text between the ``cited: begin`` and ``cited: end`` marker lines is copied byte for byte.
``tests/actors/test_agents_client.py`` compares its SHA-256 with the digest recorded in
``tests/fixtures/culture_agents_contract/SOURCE.json`` and fails on any difference, so an edit
there must be made upstream first, or the digest and the commit updated in the same change.
Anything this repository adds goes outside the markers. This module imports nothing from
culture_agents and nothing outside the standard library.
"""

# --- cited: begin ---
import http.client
import json
import os
import re
import socket
import time
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

#: The contract's ``api.json`` -> ``api_version`` this client speaks.
CONTRACT_VERSION = "4.2"
VERSION_HEADER = "Agents-Api-Version"
SOCKET_ENV = "CULTURE_AGENTS_SOCKET"
#: Seconds one request may take before the core counts as not answering.
DEFAULT_TIMEOUT = 10.0
#: A keyed request is sent at most this many times in all, always with the same key and body.
KEYED_ATTEMPTS = 3
KEYED_PAUSE = 0.2


class ClientError(Exception):
    """Base of every error this client raises on purpose."""


class CoreUnavailable(ClientError):
    """The core did not answer: no socket, a refused or reset connection, or a timeout.

    This is not a refusal: the request may or may not have taken effect. A keyed request
    may be repeated with the same key and the core returns the first result;
    ``idempotency_key`` is that key when a keyed request ended this way, else None.
    """

    def __init__(self, path: str, reason: str) -> None:
        super().__init__(f"cannot reach the core at {path}: {reason}")
        self.path = path
        self.reason = reason
        self.idempotency_key: str | None = None


class CoreRefused(ClientError):
    """The core answered with a typed error body. ``code`` and ``detail`` are data.

    ``code`` is the contract's error code (``invalid``, ``denied``, ``not_found``,
    ``conflict``, ``limit_reached``, ``unsupported``, ``unavailable`` and so on),
    ``detail`` the other fields of the error (``field``, ``retryable``, ``run_id`` ...).
    """

    def __init__(self, status: int, error: dict[str, Any]) -> None:
        self.status = status
        self.code = str(error["code"])
        self.message = str(error.get("message", ""))
        self.detail = {k: v for k, v in error.items() if k not in ("code", "message")}
        super().__init__(f"{self.code}: {self.message}")


class IncompatibleVersion(ClientError):
    """The core speaks another MAJOR than this client, or an older MINOR."""

    def __init__(self, client_version: str, server_version: str) -> None:
        super().__init__(
            f"incompatible API version: this client speaks {client_version}, "
            f"the core speaks {server_version}"
        )
        self.client_version = client_version
        self.server_version = server_version


class BadAnswer(ClientError):
    """The core answered with something that is not the contract's shape."""


@dataclass(frozen=True)
class Submission:
    """What a submit returns. ``run_token`` is the caller's to keep; it is not in the repr.

    ``run_token`` is None on a replay of an earlier key (the core returns it once).
    ``idempotency_key`` is the key that was sent: reuse it to repeat the submit.
    """

    run: dict[str, Any]
    idempotency_key: str
    run_token: str | None = field(default=None, repr=False)

    def __repr__(self) -> str:
        return f"Submission(run_id={self.run.get('id')!r}, state={self.run.get('state')!r})"


def socket_path(env: dict[str, str] | None = None) -> str:
    """The control socket path, per the contract's transport section."""
    env = os.environ if env is None else env
    if env.get(SOCKET_ENV):
        return env[SOCKET_ENV]
    if env.get("XDG_RUNTIME_DIR"):
        return os.path.join(env["XDG_RUNTIME_DIR"], "culture-agents", "core.sock")
    state_home = env.get("XDG_STATE_HOME", "")
    if not state_home.startswith("/"):
        state_home = os.path.join(env.get("HOME") or os.path.expanduser("~"), ".local", "state")
    return os.path.join(state_home, "culture-agents", "core.sock")


def parse_api_version(text: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d+)\.(\d+)", text)
    if not match:
        raise ValueError("not an API version")
    return int(match.group(1)), int(match.group(2))


def versions_compatible(client: str, server: str) -> bool:
    """Same MAJOR, and the core's MINOR is at least the client's."""
    c_major, c_minor = parse_api_version(client)
    s_major, s_minor = parse_api_version(server)
    return c_major == s_major and s_minor >= c_minor


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self._unix_path = path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect(self._unix_path)
        except OSError:
            sock.close()
            raise
        self.sock = sock


def _describe(exc: BaseException) -> str:
    if isinstance(exc, FileNotFoundError):
        return "no such socket (is the core running?)"
    if isinstance(exc, ConnectionRefusedError):
        return "connection refused (is the core running?)"
    if isinstance(exc, PermissionError):
        return "permission denied (the socket is owner-only)"
    if isinstance(exc, TimeoutError):
        return "timed out"
    return exc.__class__.__name__


def _drop_none(body: dict[str, Any]) -> dict[str, Any]:
    """Optional fields are omitted, never null."""
    return {k: v for k, v in body.items() if v is not None}


class ControlClient:
    """One connection policy for every verb; each request opens its own connection.

    ``caller`` is the principal the core records for the request, as the contract
    says: ``{"kind": "operator" | "agent", "id": <mesh id>}``. The core does not
    authenticate it. ``pause`` is the wait between keyed attempts.
    """

    def __init__(
        self,
        caller: dict[str, str],
        path: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        pause: float = KEYED_PAUSE,
    ) -> None:
        self.caller = dict(caller)
        self.path = path or socket_path()
        self.timeout = timeout
        self.pause = pause
        self._version: dict[str, Any] | None = None

    # -- transport -----------------------------------------------------------------------
    def _exchange(self, method: str, route: str, payload: bytes | None) -> tuple[int, Any]:
        headers = {VERSION_HEADER: CONTRACT_VERSION, "Accept": "application/json"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        conn = _UnixConnection(self.path, self.timeout)
        try:
            conn.request(method, route, body=payload, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            status = resp.status
        except (OSError, http.client.HTTPException) as exc:
            raise CoreUnavailable(self.path, _describe(exc)) from None
        finally:
            conn.close()
        try:
            parsed = json.loads(raw.decode("utf-8")) if raw else None
        except ValueError:  # not UTF-8, or not JSON
            parsed = None
        return status, parsed

    def _json(self, method: str, route: str, body: dict[str, Any] | None = None) -> Any:
        payload = None if body is None else json.dumps(body).encode("utf-8")
        status, parsed = self._exchange(method, route, payload)
        if not 200 <= status < 300:
            error = parsed.get("error") if isinstance(parsed, dict) else None
            if isinstance(error, dict) and isinstance(error.get("code"), str):
                raise CoreRefused(status, error)
            raise BadAnswer(f"the core answered HTTP {status} with no typed error body")
        if not isinstance(parsed, dict):
            raise BadAnswer(f"the core answered HTTP {status} with a body that is not an object")
        return parsed

    # -- version -------------------------------------------------------------------------
    def connect(self) -> dict[str, Any]:
        """``GET /v1/version``; refuse an incompatible core. Cached per client."""
        if self._version is None:
            info = self._json("GET", "/v1/version")
            server = info.get("api_version")
            try:
                ok = isinstance(server, str) and versions_compatible(CONTRACT_VERSION, server)
            except ValueError:
                raise BadAnswer("the core reports a malformed api_version") from None
            if not ok:
                raise IncompatibleVersion(CONTRACT_VERSION, str(server))
            self._version = info
        return self._version

    # -- requests ------------------------------------------------------------------------
    def _get(self, route: str) -> dict[str, Any]:
        self.connect()
        return self._json("GET", route)

    def post_keyed(self, route: str, body: dict[str, Any]) -> dict[str, Any]:
        """POST a body that carries an ``idempotency_key``; retry it when the core did not answer.

        A timeout, a refused or reset connection and an ``unavailable`` answer are retried with
        the identical body and key, so the core takes effect once and replays the rest. Any other
        typed refusal is final. After the last attempt the error is raised as it was; a
        ``CoreUnavailable`` then names the key, so the caller can repeat the request with it.
        A body without a key is refused here (``ValueError``) and nothing is sent: the core
        could not tell its retry from a new request.
        """
        key = body.get("idempotency_key")
        if not isinstance(key, str) or not key:
            raise ValueError("a keyed request needs a non-empty idempotency_key")
        self.connect()
        for attempt in range(1, KEYED_ATTEMPTS + 1):
            try:
                return self._json("POST", route, body)
            except (CoreUnavailable, CoreRefused) as exc:
                wait = self._retry_wait(exc, key, last=attempt == KEYED_ATTEMPTS)
            time.sleep(wait)
        raise AssertionError("unreachable")  # pragma: no cover

    def _retry_wait(self, exc: ClientError, key: str, *, last: bool) -> float:
        """Seconds to wait before the request is sent again; raises ``exc`` when it is final."""
        if isinstance(exc, CoreUnavailable):
            if last:
                exc.idempotency_key = key
                raise exc
            return self.pause
        if last or not isinstance(exc, CoreRefused) or exc.code != "unavailable":
            raise exc
        after = exc.detail.get("retry_after_ms")
        return after / 1000 if isinstance(after, (int, float)) else self.pause

    def submit(
        self,
        agent_id: str,
        harness: str,
        repo: str,
        task: str,
        *,
        base_commit: str | None = None,
        deadline: str | None = None,
        idempotency_key: str | None = None,
        caller_ref: dict[str, Any] | None = None,
    ) -> Submission:
        """``POST /v1/runs``: queue a run; the token comes back once, in the Submission.

        ``base_commit`` is the full 40-hex commit the run starts from (API 4.2),
        ``deadline`` an absolute UTC time (RFC 3339, ``Z``), ``caller_ref`` the
        optional ``{"scheme": ..., "values": {...}}`` reference the core stores and
        never acts on. Without a key (None) one is made; it is in the returned Submission,
        or in the ``CoreUnavailable`` when no answer came. An empty key is refused.
        """
        key = f"ref-{uuid.uuid4().hex}" if idempotency_key is None else idempotency_key
        body = _drop_none(
            {
                "agent_id": agent_id,
                "harness": harness,
                "repo": repo,
                "task": task,
                "caller": self.caller,
                "idempotency_key": key,
                "base_commit": base_commit,
                "deadline": deadline,
                "caller_ref": caller_ref,
            }
        )
        done = self.post_keyed("/v1/runs", body)
        run = done.get("run")
        if not isinstance(run, dict):
            raise BadAnswer("the core's submit answer has no run")
        token = done.get("run_token")
        return Submission(run, key, token if isinstance(token, str) else None)

    def show(self, run_id: str) -> dict[str, Any]:
        """``GET /v1/runs/{id}``: the run."""
        return self._get(f"/v1/runs/{quote(run_id, safe='')}")

    def result(self, run_id: str) -> dict[str, Any]:
        """``GET /v1/runs/{id}/result``: the run's result. ``final_message`` is absent when none."""
        return self._get(f"/v1/runs/{quote(run_id, safe='')}/result")

    def cancel(
        self,
        run_id: str,
        *,
        run_token: str | None = None,
        without_token: bool = False,
        reason: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """``POST /v1/runs/{id}/cancel`` with the run's token, or ``without_token=True``.

        The tokenless cancel is the socket owner's, accepted only on the core's own
        control socket, and the run records it. Give exactly one of the two.
        """
        if without_token == (run_token is not None):
            raise ValueError("give exactly one of run_token and without_token=True")
        authority: dict[str, Any] = {}
        if without_token:
            authority["without_token"] = True
        if run_token is not None:
            authority["run_token"] = run_token
        key = f"ref-{uuid.uuid4().hex}" if idempotency_key is None else idempotency_key
        body = _drop_none(
            {"caller": self.caller, "reason": reason, "idempotency_key": key, **authority}
        )
        return self.post_keyed(f"/v1/runs/{quote(run_id, safe='')}/cancel", body)


# --- cited: end ---
