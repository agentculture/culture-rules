"""The fake core's socket directory stays short whatever ``TMPDIR`` says.

A Unix socket path is limited to about 100 characters, so a long ``TMPDIR`` (a CI runner's, a
sandbox's) must not make every fake-core test fail to bind.
"""

from __future__ import annotations

import tempfile

from tests.actors.fake_agents_core import FakeAgentsCore, remove_dir, short_socket_dir

SOCKET_PATH_LIMIT = 100


def test_a_long_tmpdir_still_gives_a_socket_path_that_binds(tmp_path, monkeypatch) -> None:
    long_dir = tmp_path / ("x" * 120)
    long_dir.mkdir()
    monkeypatch.setenv("TMPDIR", str(long_dir))
    monkeypatch.setattr(tempfile, "tempdir", str(long_dir))  # the module caches its choice
    directory = short_socket_dir()
    try:
        socket_path = directory / "core.sock"
        assert len(str(socket_path)) < SOCKET_PATH_LIMIT
        core = FakeAgentsCore(socket_path)
        core.close()
    finally:
        remove_dir(directory)


def test_each_directory_is_fresh_and_private(monkeypatch) -> None:
    first, second = short_socket_dir(), short_socket_dir()
    try:
        assert first != second
        assert first.stat().st_mode & 0o077 == 0
    finally:
        remove_dir(first)
        remove_dir(second)
