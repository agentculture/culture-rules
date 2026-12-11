"""t8: the run token file store (c28, h20)."""

from __future__ import annotations

import os
import secrets
import shutil
import stat
from pathlib import Path

import pytest

from culture_rules.actors import run_tokens as rt

AR_1, AR_2 = "ar_1", "ar_2"


@pytest.fixture
def state_dir():
    """A state directory outside /tmp (pytest's tmp_path lives there, which is refused)."""
    base = Path.home() / ".local" / "state"
    base.mkdir(parents=True, exist_ok=True)
    root = Path(os.path.realpath(base)) / f"culture-rules-test-{secrets.token_hex(6)}"
    root.mkdir(mode=0o700)
    yield root
    shutil.rmtree(root, ignore_errors=True)


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _token() -> str:
    return secrets.token_hex(16)


def test_save_creates_0700_directory_and_0600_file(state_dir):
    tokens = rt.RunTokenStore(state_dir)
    token = _token()
    path = tokens.save(AR_1, token)
    assert _mode(path) == 0o600
    assert _mode(path.parent) == 0o700
    assert path.parent == tokens.directory


def test_read_returns_what_was_saved(state_dir):
    tokens = rt.RunTokenStore(state_dir)
    token = _token()
    tokens.save(AR_1, token)
    assert tokens.read(AR_1) == token


def test_read_missing_is_none(state_dir):
    assert rt.RunTokenStore(state_dir).read(AR_1) is None


def test_remove_deletes_and_missing_is_fine(state_dir):
    tokens = rt.RunTokenStore(state_dir)
    path = tokens.save(AR_1, _token())
    assert tokens.remove(AR_1) is True
    assert not path.exists()
    assert tokens.remove(AR_1) is False


def test_save_replaces_and_leaves_no_temp_files(state_dir):
    tokens = rt.RunTokenStore(state_dir)
    tokens.save(AR_1, _token())
    second = _token()
    path = tokens.save(AR_1, second)
    assert tokens.read(AR_1) == second
    assert _mode(path) == 0o600
    assert [p.name for p in tokens.directory.iterdir()] == [path.name]


def test_a_loose_directory_is_refused_and_the_error_has_no_token(state_dir):
    tokens = rt.RunTokenStore(state_dir)
    tokens.save(AR_1, _token())
    tokens.directory.chmod(0o755)
    token = _token()
    with pytest.raises(rt.RunTokenError) as caught:
        tokens.save(AR_2, token)
    assert token not in str(caught.value)


def test_a_loose_file_is_refused_on_read(state_dir):
    tokens = rt.RunTokenStore(state_dir)
    path = tokens.save(AR_1, _token())
    path.chmod(0o644)
    with pytest.raises(rt.RunTokenError):
        tokens.read(AR_1)


def test_tmp_is_refused(tmp_path):
    with pytest.raises(rt.RunTokenError):
        rt.RunTokenStore(tmp_path)
    with pytest.raises(rt.RunTokenError):
        rt.RunTokenStore("/tmp")


def test_tmp_through_a_symlink_is_refused(tmp_path, state_dir):
    link = state_dir / "link"
    link.symlink_to(tmp_path)
    with pytest.raises(rt.RunTokenError):
        rt.RunTokenStore(link)


@pytest.mark.parametrize("bad", ["", "../x", "a/b", ".hidden", "a b", "x" * 200])
def test_unsafe_run_ids_are_refused(state_dir, bad):
    tokens = rt.RunTokenStore(state_dir)
    token = _token()
    with pytest.raises(rt.RunTokenError):
        tokens.save(bad, token)


def test_empty_token_is_refused(state_dir):
    tokens = rt.RunTokenStore(state_dir)
    with pytest.raises(rt.RunTokenError):
        tokens.save(AR_1, "")


def test_default_state_dir_follows_xdg(monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", "/var/lib/x")
    assert rt.default_state_dir() == Path("/var/lib/x/culture-rules")
    monkeypatch.delenv("XDG_STATE_HOME")
    monkeypatch.setenv("HOME", "/home/someone")
    assert rt.default_state_dir() == Path("/home/someone/.local/state/culture-rules")
