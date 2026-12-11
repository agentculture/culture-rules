"""h20, h5: after a submit the token is in no collection, event, audit entry or log line.

The submit is played by a stand-in for the actor (a later task): write the record, receive a
made-up token from a fake core, save it to the token file, set the run id, then audit.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import shutil
from pathlib import Path

import pytest

from culture_rules.actors import run_records as rr
from culture_rules.actors import run_tokens as rt
from culture_rules.engine.audit import AuditLog
from culture_rules.store.memory import MemoryStore


class FakeCore:
    """Returns a run id and, once, a made-up token built at run time."""

    def __init__(self) -> None:
        self.token = secrets.token_hex(24)
        self.run_id = f"ar_{secrets.token_hex(4)}"

    def submit(self) -> tuple[str, str]:
        return self.run_id, self.token


@pytest.fixture
def state_dir():
    base = Path.home() / ".local" / "state"
    base.mkdir(parents=True, exist_ok=True)
    root = Path(os.path.realpath(base)) / f"culture-rules-test-{secrets.token_hex(6)}"
    root.mkdir(mode=0o700)
    yield root
    shutil.rmtree(root, ignore_errors=True)


def _submit(store, tokens, core, caplog):
    log = logging.getLogger("culture_rules.actors.run_agent_stand_in")
    caplog.set_level(logging.DEBUG)
    rec = rr.write_record(
        store, run_id="run_1", step_id="s1", attempt=1, actor="worker", machine="node-a"
    )
    run_id, token = core.submit()
    tokens.save(run_id, token)
    after = rr.set_agent_run_id(store, rec["id"], run_id)
    AuditLog(host="node-a").write(
        store,
        identity="node-a",
        verb="agent_run.submit",
        collection=rr.AGENT_RUN_RECORDS,
        target_id=rec["id"],
        before=rec,
        after=after,
    )
    log.info("submitted %s", run_id)
    return run_id


def _everything(store, caplog) -> str:
    names = list(store._backend.data)  # every collection, events and audit included
    dumped = {name: store.find(name) for name in names}
    changes = [c.document for c in store._backend.log]  # the whole change feed
    return json.dumps([dumped, changes], default=str) + caplog.text


def test_token_is_in_no_collection_event_audit_or_log(state_dir, caplog):
    store, core = MemoryStore(), FakeCore()
    tokens = rt.RunTokenStore(state_dir)
    run_id = _submit(store, tokens, core, caplog)
    assert "audit" in store._backend.data
    assert core.token not in _everything(store, caplog)
    assert run_id in _everything(store, caplog)


def test_token_file_exists_with_modes_then_goes_when_terminal(state_dir, caplog):
    store, core = MemoryStore(), FakeCore()
    tokens = rt.RunTokenStore(state_dir)
    run_id = _submit(store, tokens, core, caplog)
    path = tokens.path_for(run_id)
    assert path.read_text(encoding="utf-8").strip() == core.token
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    assert oct(path.parent.stat().st_mode & 0o777) == "0o700"
    assert not str(path).startswith("/tmp/")
    rr.mark_terminal(store, rr.record_id("run_1", "s1", 1), "succeeded")
    tokens.remove(run_id)
    assert not path.exists()
    assert core.token not in _everything(store, caplog)
