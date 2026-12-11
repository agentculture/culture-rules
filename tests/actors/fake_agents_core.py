"""A fake culture-agents core: HTTP over a Unix socket, answering from the cited fixtures.

Standard library only. ``FakeAgentsCore(socket_path)`` listens at once; ``close()`` stops it. It
records every request (``requests``, ``seen``), answers each route from the contract fixtures,
and lets a test replace one route's answer (``respond``), answer through a ``handler`` first, or
make POSTs take effect but answer too late (``post_stalls``, which makes a client time out). Unix
socket paths are limited to about 100 characters: create the socket in a short temporary
directory (``short_socket_dir``, which does not follow ``TMPDIR``).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socketserver
import tempfile
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from tests.actors.agents_contract import RUN_ID, fixture

__all__ = ["FakeAgentsCore", "RUN_ID", "remove_dir", "short_socket_dir"]

POST = "POST"
_SEGMENT = r"[^/]+"
#: route key -> (status, fixture payload). ``{id}`` matches one path segment.
DEFAULTS: dict[str, tuple[int, Any]] = {
    "GET /v1/version": (200, fixture("version", "root.current")),
    "POST /v1/runs": (201, fixture("control-action", "submit_response.queued")),
    "GET /v1/runs/{id}": (200, fixture("run", "root.running")),
    "GET /v1/runs/{id}/result": (200, fixture("run", "run_result.succeeded")),
    "POST /v1/runs/{id}/cancel": (202, fixture("control-action", "accepted_response.cancel")),
}
_PATTERNS = [
    (key, re.compile("^" + key.split(" ", 1)[1].replace("{id}", _SEGMENT) + "$"))
    for key in DEFAULTS
]


_SHORT_ROOTS = ("/tmp", "/var/tmp")  # nosec B108 - a fresh mkdtemp directory under one
"""Short system directories tried first: ``TMPDIR`` can be too long for a socket path."""


def short_socket_dir() -> Path:
    """A fresh short directory for a socket; the caller removes it with ``shutil.rmtree``.

    ``tempfile.mkdtemp`` makes it (an unpredictable name, mode 0700) under the first of
    :data:`_SHORT_ROOTS` that is a writable directory, whatever ``TMPDIR`` says, and under the
    default temporary directory only when none is.
    """
    for root in _SHORT_ROOTS:
        if os.path.isdir(root) and os.access(root, os.W_OK | os.X_OK):
            return Path(tempfile.mkdtemp(prefix="ac-", dir=root))
    return Path(tempfile.mkdtemp(prefix="ac-"))


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    core: FakeAgentsCore


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args: Any) -> None:  # keep test output clean
        pass

    def _route(self, method: str) -> None:
        core = self.server.core  # type: ignore[attr-defined]
        path = urlsplit(self.path).path
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        body = json.loads(raw) if raw else None
        core.requests.append(
            {
                "method": method,
                "path": path,
                "body": body,
                "version_header": self.headers.get("Agents-Api-Version"),
            }
        )
        if method == POST and isinstance(body, dict):
            core.keyed.add((path, body.get("idempotency_key")))
        # the answer is worked out (and any effect taken) before a stall, as in a real core
        answer = core.handler(method, path, body) if core.handler is not None else None
        if answer is None:
            answer = self._fixture_answer(core, method, path)
        if method == POST and core.post_stalls:
            time.sleep(core.post_stalls.pop(0))  # past the client's timeout: no answer in time
            return
        self._json(*answer)

    @staticmethod
    def _fixture_answer(core: FakeAgentsCore, method: str, path: str) -> tuple[int, Any]:
        for key, pattern in _PATTERNS:
            if key.split(" ", 1)[0] == method and pattern.match(path):
                return core.overrides.get(key, DEFAULTS[key])
        return 404, fixture("error", "root.not-found")

    def _json(self, status: int, payload: Any) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        self._route("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._route(POST)


class FakeAgentsCore:
    """Serve the contract fixtures on ``socket_path`` until :meth:`close`."""

    def __init__(self, socket_path: Path) -> None:
        self.socket_path = socket_path
        self.requests: list[dict[str, Any]] = []
        self.overrides: dict[str, tuple[int, Any]] = {}
        #: One entry per POST: sleep this long before answering (the request is recorded and,
        #: as in a real core, took effect). Used to make the client time out.
        self.post_stalls: list[float] = []
        #: Distinct (path, idempotency key) pairs seen: what a core that honours keys acted on.
        self.keyed: set[tuple[str, Any]] = set()
        #: Optional ``(method, path, body) -> (status, payload) | None``: answers before the
        #: fixtures (None falls through to them). A stateful core plugs in here.
        self.handler: Callable[[str, str, Any], tuple[int, Any] | None] | None = None
        self._server: _Server | None = None
        self.start()

    def start(self) -> None:
        """Listen on the socket (again, after :meth:`stop`)."""
        server = _Server(str(self.socket_path), _Handler)
        server.core = self
        self._server = server
        threading.Thread(
            target=lambda: server.serve_forever(poll_interval=0.01), daemon=True
        ).start()

    def stop(self) -> None:
        """Go away as a stopped core does: nothing listens and the socket file is gone."""
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        self.socket_path.unlink(missing_ok=True)

    def respond(self, key: str, status: int, payload: Any) -> None:
        """Replace one route's answer; ``key`` like ``"POST /v1/runs"``."""
        self.overrides[key] = (status, payload)

    def seen(self, method: str, path: str) -> list[dict[str, Any]]:
        return [r for r in self.requests if r["method"] == method and r["path"] == path]

    def effects(self, path: str) -> int:
        """Distinct keys seen on ``path``."""
        return len([k for k in self.keyed if k[0] == path])

    def close(self) -> None:
        self.stop()


def remove_dir(directory: Path) -> None:
    shutil.rmtree(directory, ignore_errors=True)
