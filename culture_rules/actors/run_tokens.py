"""The run token's file store (spec c28): one file per culture-agents run, this node only.

culture-agents' core returns a run's secret ``run_token`` once, at submit; it is needed later
to cancel the run. culture-rules' store is replicated to every member of the replica set, so
the token is never written there. It is kept here instead: a file of mode 0600 in a directory
of mode 0700, under the node's state directory, on the machine the actor is pinned to, and it
is removed when the run is terminal.

The node has no state directory of its own yet, so the root is a parameter. The intended
default (:func:`default_state_dir`) is ``${XDG_STATE_HOME:-$HOME/.local/state}/culture-rules``;
the tokens go in its ``run-tokens`` subdirectory. Any root under ``/tmp`` is refused.

The token is never logged and never put in an exception message. Standard library only.
"""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path

__all__ = ["RunTokenError", "RunTokenStore", "default_state_dir", "TOKENS_SUBDIR"]

TOKENS_SUBDIR = "run-tokens"
_DIR_MODE, _FILE_MODE = 0o700, 0o600
_FORBIDDEN_ROOT = Path(os.sep, "tmp")  # the very path we refuse, never written to
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class RunTokenError(Exception):
    """The token store refused: a bad path, id or mode. Never carries a token."""


def default_state_dir(environ: dict[str, str] | None = None) -> Path:
    """``${XDG_STATE_HOME:-$HOME/.local/state}/culture-rules``."""
    env = os.environ if environ is None else environ
    base = env.get("XDG_STATE_HOME")
    if base and os.path.isabs(base):
        return Path(base) / "culture-rules"
    home = env.get("HOME") or str(Path.home())
    return Path(home) / ".local" / "state" / "culture-rules"


def _under_tmp(path: Path) -> bool:
    resolved = Path(os.path.realpath(path))
    return resolved == _FORBIDDEN_ROOT or _FORBIDDEN_ROOT in resolved.parents


class RunTokenStore:
    """Save, read and remove a run's token, keyed by the culture-agents run id."""

    def __init__(self, state_dir: str | os.PathLike[str]) -> None:
        root = Path(state_dir)
        if not root.is_absolute():
            raise RunTokenError("the state directory must be an absolute path")
        if _under_tmp(root):
            raise RunTokenError("the state directory must not be under /tmp")
        self.directory = root / TOKENS_SUBDIR

    def path_for(self, agent_run_id: str) -> Path:
        if not isinstance(agent_run_id, str) or not _RUN_ID_RE.match(agent_run_id):
            raise RunTokenError("the run id is not safe to use as a file name")
        return self.directory / agent_run_id

    def _ensure_directory(self) -> None:
        self.directory.mkdir(mode=_DIR_MODE, parents=True, exist_ok=True)
        self._check_directory()

    def _check_directory(self) -> None:
        info = os.lstat(self.directory)
        if not stat.S_ISDIR(info.st_mode):
            raise RunTokenError("the token directory is not a directory")
        if stat.S_IMODE(info.st_mode) != _DIR_MODE or info.st_uid != os.getuid():
            raise RunTokenError("the token directory must be mode 0700 and ours")

    def save(self, agent_run_id: str, token: str) -> Path:
        """Write the token atomically: created 0600 (never widened), then renamed into place."""
        if not isinstance(token, str) or not token:
            raise RunTokenError("the token must be a non-empty string")
        path = self.path_for(agent_run_id)
        self._ensure_directory()
        temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, _FILE_MODE)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(token + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, path)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
        return path

    def read(self, agent_run_id: str) -> str | None:
        """The token, or None when there is no file. A file that is not 0600 and ours is refused."""
        path = self.path_for(agent_run_id)
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            info = os.fstat(handle.fileno())
            if stat.S_IMODE(info.st_mode) != _FILE_MODE or info.st_uid != os.getuid():
                raise RunTokenError("the token file must be mode 0600 and ours")
            return handle.read().strip() or None

    def remove(self, agent_run_id: str) -> bool:
        """Delete the token file; True if there was one. A missing file is not an error."""
        try:
            self.path_for(agent_run_id).unlink()
        except FileNotFoundError:
            return False
        return True
