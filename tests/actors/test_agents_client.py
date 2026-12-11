"""The cited control-API client: drift against its recorded source, and its wire behaviour.

Requests the client sends and answers the fake core gives are validated against the schemas
and fixtures cited from culture-agents' contract (``tests/fixtures/culture_agents_contract/``).
"""

from __future__ import annotations

import ast
import hashlib
import re
import sys
import threading
import time
from pathlib import Path

import pytest

from culture_rules.actors import agents_client as ac
from tests.actors import agents_contract as contract
from tests.actors.agents_contract import RUN_ID, errors_for, fixture
from tests.actors.fake_agents_core import FakeAgentsCore, remove_dir, short_socket_dir

MODULE_PATH = Path(ac.__file__)
BEGIN = "# --- cited: begin ---"
END = "# --- cited: end ---"
CALLER = {"kind": "agent", "id": "thor-rules"}
REPO = "/srv/repos/demo"
BASE = "3f786850e387550fdab836ed7e6dc881de23001b"
SUBMIT_TARGET = "control-action.json#/$defs/submit_request"
CANCEL_TARGET = "control-action.json#/$defs/cancel_request"
RUN_ROUTE = f"/v1/runs/{RUN_ID}"
CANCEL_ROUTE = f"{RUN_ROUTE}/cancel"
RUNS_ROUTE = "/v1/runs"
ACTION = "control-action"
VERSION_ROUTE = "GET /v1/version"
SUBMIT_ROUTE = "POST /v1/runs"
CURRENT = "root.current"
QUEUED = "submit_response.queued"
TOKEN_KEY = "run_token"
NO_TOKEN_KEY = "without_token"
FINAL_KEY = "final_message"
API_VERSION_KEY = "api_version"
IDEM_KEY = "idempotency_key"
HTTP_POST = "POST"
UTF8 = "utf-8"
ERROR_DIR = "error"
RUN_RESULT = "run.json#/$defs/run_result"
VERSION_DIR = "version"
CALLER_KEY = "caller"


def cited_part(source: str) -> str:
    """The text between the marker lines, exclusive of them."""
    lines = source.splitlines(keepends=True)
    begin = [i for i, line in enumerate(lines) if line.strip() == BEGIN]
    end = [i for i, line in enumerate(lines) if line.strip() == END]
    assert len(begin) == 1
    assert len(end) == 1
    assert begin[0] < end[0]
    return "".join(lines[begin[0] + 1 : end[0]])


def digest(text: str) -> str:
    return hashlib.sha256(text.encode(UTF8)).hexdigest()


@pytest.fixture
def fake():
    directory = short_socket_dir()
    core = FakeAgentsCore(directory / "core.sock")
    try:
        yield core
    finally:
        core.close()
        remove_dir(directory)


@pytest.fixture
def client(fake):
    return ac.ControlClient(CALLER, path=str(fake.socket_path), timeout=0.3, pause=0.0)


def submit(client, **extra):
    return client.submit("thor-culture-agents", "claude-code", REPO, "do the thing", **extra)


# -- the citation: drift, header, boundaries ---------------------------------------------------


def test_the_cited_part_matches_the_recorded_source_digest() -> None:
    recorded = contract.source_record()["cited_sha256"]
    assert digest(cited_part(MODULE_PATH.read_text(encoding=UTF8))) == recorded


def test_the_drift_check_fails_when_the_cited_part_is_edited() -> None:
    source = MODULE_PATH.read_text(encoding=UTF8)
    edited = source.replace("KEYED_ATTEMPTS = 3", "KEYED_ATTEMPTS = 4")
    assert edited != source
    assert digest(cited_part(edited)) != contract.source_record()["cited_sha256"]


def test_text_outside_the_markers_does_not_change_the_digest() -> None:
    source = MODULE_PATH.read_text(encoding=UTF8)
    assert digest(cited_part(source + "\n# an addition of ours\n")) == digest(cited_part(source))


def test_the_header_names_the_recorded_source_commit() -> None:
    record = contract.source_record()
    header = MODULE_PATH.read_text(encoding=UTF8).split(BEGIN, 1)[0]
    assert f"Source commit: {record['source_commit']}" in header
    assert record["source_path"] in header


def test_the_recorded_commit_looks_like_a_git_commit() -> None:
    assert re.fullmatch(r"[0-9a-f]{7,40}", contract.source_record()["source_commit"])


def test_the_client_speaks_the_contract_version_the_fixtures_pin() -> None:
    pinned = contract.source_record()["contract_version"]
    assert ac.CONTRACT_VERSION == pinned
    assert fixture(VERSION_DIR, CURRENT)[API_VERSION_KEY] == pinned


def test_the_module_imports_only_the_standard_library() -> None:
    tree = ast.parse(MODULE_PATH.read_text(encoding=UTF8))
    top = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            top.update(alias.name.split(".")[0] for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            top.add((node.module or "").split(".")[0])
    assert top
    assert top <= set(sys.stdlib_module_names)


def test_the_module_has_no_print_and_no_logging() -> None:
    text = MODULE_PATH.read_text(encoding=UTF8)
    assert "print(" not in text
    assert "logging" not in text


# -- the cited contract: every copied fixture is valid ----------------------------------------


@pytest.mark.parametrize(
    "path", contract.fixture_paths(), ids=lambda p: f"{p.parent.name}/{p.name}"
)
def test_every_copied_fixture_is_valid_against_its_schema(path) -> None:
    body = contract.load_json(path)
    assert errors_for(contract.fixture_target(path), body) == []


def test_the_validator_rejects_a_bad_request() -> None:
    bad = {**fixture(ACTION, "submit_request.minimal"), "extra": 1}
    assert errors_for(SUBMIT_TARGET, bad)


# -- connect and the version check ------------------------------------------------------------


def test_connect_sends_the_version_header_and_caches(client, fake) -> None:
    info = client.connect()
    client.connect()
    seen = fake.seen("GET", "/v1/version")
    assert len(seen) == 1
    assert seen[0]["version_header"] == ac.CONTRACT_VERSION
    assert errors_for("version.json", info) == []


@pytest.mark.parametrize(VERSION_DIR, ["5.0", "3.3", "4.1"])
def test_a_core_of_another_major_or_an_older_minor_is_refused(client, fake, version) -> None:
    fake.respond(VERSION_ROUTE, 200, {**fixture(VERSION_DIR, CURRENT), API_VERSION_KEY: version})
    with pytest.raises(ac.IncompatibleVersion) as caught:
        client.show(RUN_ID)
    assert caught.value.server_version == version
    assert fake.seen("GET", RUN_ROUTE) == []


def test_a_newer_minor_is_accepted(client, fake) -> None:
    fake.respond(VERSION_ROUTE, 200, {**fixture(VERSION_DIR, CURRENT), API_VERSION_KEY: "4.9"})
    assert client.show(RUN_ID)["id"] == RUN_ID


def test_a_malformed_core_version_is_a_bad_answer(client, fake) -> None:
    fake.respond(VERSION_ROUTE, 200, {**fixture(VERSION_DIR, CURRENT), API_VERSION_KEY: "x"})
    with pytest.raises(ac.BadAnswer):
        client.connect()


# -- submit ---------------------------------------------------------------------------------


def test_submit_sends_every_field_and_the_body_is_a_valid_request(client, fake) -> None:
    ref = {"scheme": "culture-rules", "values": {"workflow": "w-1", "step": "s-2"}}
    done = submit(
        client,
        base_commit=BASE,
        deadline="2030-01-01T00:00:00Z",
        idempotency_key="k-1",
        caller_ref=ref,
    )
    body = fake.seen(HTTP_POST, RUNS_ROUTE)[0]["body"]
    assert errors_for(SUBMIT_TARGET, body) == []
    assert body["base_commit"] == BASE
    assert body["deadline"] == "2030-01-01T00:00:00Z"
    assert body["caller_ref"] == ref
    assert body[CALLER_KEY] == CALLER
    assert done.idempotency_key == "k-1"


def test_submit_without_a_base_commit_omits_it_and_every_optional_field(client, fake) -> None:
    submit(client)
    body = fake.seen(HTTP_POST, RUNS_ROUTE)[0]["body"]
    assert errors_for(SUBMIT_TARGET, body) == []
    assert set(body) == {"agent_id", "harness", "repo", "task", CALLER_KEY, IDEM_KEY}


def test_the_contracts_base_commit_fixture_is_what_the_client_sends(client, fake) -> None:
    sample = fixture(ACTION, "submit_request.with-base-commit")
    client.submit(
        sample["agent_id"],
        sample["harness"],
        sample["repo"],
        sample["task"],
        base_commit=sample["base_commit"],
        idempotency_key="k-2",
    )
    body = fake.seen(HTTP_POST, RUNS_ROUTE)[0]["body"]
    assert body == {**sample, CALLER_KEY: CALLER, IDEM_KEY: "k-2"}


def test_submit_makes_a_valid_key_when_none_is_given(client) -> None:
    done = submit(client)
    assert errors_for("common.json#/$defs/idempotency_key", done.idempotency_key) == []


def test_submit_returns_the_run_and_the_token_once(client) -> None:
    done = submit(client)
    expected = fixture(ACTION, QUEUED)
    assert done.run == expected["run"]
    assert done.run_token == expected[TOKEN_KEY]
    assert errors_for("control-action.json#/$defs/submit_response", expected) == []


def test_a_replayed_submit_has_no_token(client, fake) -> None:
    fake.respond(SUBMIT_ROUTE, 201, fixture(ACTION, "submit_response.replayed"))
    assert submit(client, idempotency_key="k-3").run_token is None


def test_the_token_is_in_no_repr_or_str(client) -> None:
    done = submit(client)
    assert done.run_token is not None
    assert done.run_token not in repr(done)
    assert done.run_token not in str(done)


# -- show and result -------------------------------------------------------------------------


def test_show_returns_a_valid_run(client) -> None:
    run = client.show(RUN_ID)
    assert run == fixture("run", "root.running")
    assert errors_for("run.json", run) == []


def test_result_without_a_final_message(client) -> None:
    result = client.result(RUN_ID)
    assert result == fixture("run", "run_result.succeeded")
    assert FINAL_KEY not in result
    assert errors_for(RUN_RESULT, result) == []


def test_result_with_a_final_message_passes_it_on(client, fake) -> None:
    sample = fixture("run", "run_result.succeeded-with-final-message")
    fake.respond("GET /v1/runs/{id}/result", 200, sample)
    result = client.result(RUN_ID)
    assert result[FINAL_KEY] == sample[FINAL_KEY]
    assert errors_for(RUN_RESULT, result) == []


# -- cancel ----------------------------------------------------------------------------------


def test_cancel_with_the_token_sends_it_and_a_valid_request(client, fake) -> None:
    token = fixture(ACTION, "cancel_request.minimal")[TOKEN_KEY]
    client.cancel(RUN_ID, run_token=token, reason="wrong repository", idempotency_key="c-1")
    body = fake.seen(HTTP_POST, CANCEL_ROUTE)[0]["body"]
    assert errors_for(CANCEL_TARGET, body) == []
    assert body[TOKEN_KEY] == token
    assert NO_TOKEN_KEY not in body


def test_cancel_without_the_token_sends_the_marker_only(client, fake) -> None:
    client.cancel(RUN_ID, without_token=True, idempotency_key="c-2")
    body = fake.seen(HTTP_POST, CANCEL_ROUTE)[0]["body"]
    assert errors_for(CANCEL_TARGET, body) == []
    assert body[NO_TOKEN_KEY] is True
    assert TOKEN_KEY not in body


@pytest.mark.parametrize("kwargs", [{}, {TOKEN_KEY: "x", NO_TOKEN_KEY: True}])
def test_cancel_needs_exactly_one_authority(client, fake, kwargs) -> None:
    with pytest.raises(ValueError):
        client.cancel(RUN_ID, **kwargs)
    assert fake.seen(HTTP_POST, CANCEL_ROUTE) == []


def test_cancel_returns_the_accepted_record(client) -> None:
    done = client.cancel(RUN_ID, without_token=True)
    assert done == fixture(ACTION, "accepted_response.cancel")
    assert errors_for("control-action.json#/$defs/accepted_response", done) == []


# -- refusals are data -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "status", "code"),
    [
        ("root.denied", 403, "denied"),
        ("root.not-found", 404, "not_found"),
        ("root.invalid-with-field", 400, "invalid"),
        ("root.conflict-idempotency-key", 409, "conflict"),
        ("root.limit-reached", 429, "limit_reached"),
    ],
)
def test_a_refusal_carries_the_cores_code_and_fields(client, fake, name, status, code) -> None:
    body = fixture(ERROR_DIR, name)
    assert errors_for("error.json", body) == []
    fake.respond(SUBMIT_ROUTE, status, body)
    with pytest.raises(ac.CoreRefused) as caught:
        submit(client, idempotency_key="k-4")
    refused = caught.value
    assert (refused.status, refused.code) == (status, code)
    assert refused.message == body[ERROR_DIR]["message"]
    expected = {k: v for k, v in body[ERROR_DIR].items() if k not in ("code", "message")}
    assert refused.detail == expected
    assert len(fake.seen(HTTP_POST, RUNS_ROUTE)) == 1


def test_an_untyped_error_answer_is_a_bad_answer(client, fake) -> None:
    fake.respond("GET /v1/runs/{id}", 500, {"oops": True})
    with pytest.raises(ac.BadAnswer):
        client.show(RUN_ID)


def test_a_core_that_does_not_answer_is_not_a_refusal(tmp_path) -> None:
    client = ac.ControlClient(CALLER, str(tmp_path / "n.sock"))
    with pytest.raises(ac.CoreUnavailable) as caught:
        client.show(RUN_ID)
    assert not isinstance(caught.value, ac.CoreRefused)
    assert "no such socket" in caught.value.reason


# -- the keyed retry -------------------------------------------------------------------------


def test_a_lost_answer_is_retried_with_the_same_body_and_key(client, fake) -> None:
    fake.post_stalls = [0.8]  # the first request takes effect; its answer comes too late
    done = submit(client, idempotency_key="k-5", base_commit=BASE)
    posts = fake.seen(HTTP_POST, RUNS_ROUTE)
    assert len(posts) == 2
    assert posts[0]["body"] == posts[1]["body"]
    assert fake.effects(RUNS_ROUTE) == 1
    assert done.run["id"] == fixture(ACTION, QUEUED)["run"]["id"]


def test_a_lost_cancel_answer_is_retried_with_the_same_key(client, fake) -> None:
    fake.post_stalls = [0.8]
    client.cancel(RUN_ID, without_token=True, idempotency_key="c-3")
    posts = fake.seen(HTTP_POST, CANCEL_ROUTE)
    assert [p["body"][IDEM_KEY] for p in posts] == ["c-3", "c-3"]


def test_the_retries_stop_after_three_attempts(client, fake) -> None:
    fake.post_stalls = [0.5] * 3
    with pytest.raises(ac.CoreUnavailable):
        submit(client, idempotency_key="k-6")
    assert len(fake.seen(HTTP_POST, RUNS_ROUTE)) == ac.KEYED_ATTEMPTS


def test_an_unavailable_answer_is_retried_then_succeeds(client, fake) -> None:
    fake.respond(SUBMIT_ROUTE, 503, fixture(ERROR_DIR, "root.unavailable-retry-shortly"))

    def recover() -> None:
        while not fake.seen(HTTP_POST, RUNS_ROUTE):
            time.sleep(0.005)
        fake.respond(SUBMIT_ROUTE, 201, fixture(ACTION, QUEUED))

    threading.Thread(target=recover, daemon=True).start()
    done = submit(client, idempotency_key="k-7")
    assert done.run["state"] == "queued"
    assert len(fake.seen(HTTP_POST, RUNS_ROUTE)) >= 2


# -- the socket path -------------------------------------------------------------------------


def test_the_socket_path_follows_the_contracts_order() -> None:
    explicit = {ac.SOCKET_ENV: "/s/explicit.sock", "XDG_RUNTIME_DIR": "/run/u"}
    assert ac.socket_path(explicit) == "/s/explicit.sock"
    assert ac.socket_path({"XDG_RUNTIME_DIR": "/run/u"}) == "/run/u/culture-agents/core.sock"
    state = {"XDG_STATE_HOME": "/st", "HOME": "/h"}
    assert ac.socket_path(state) == "/st/culture-agents/core.sock"
    assert ac.socket_path({"HOME": "/h"}) == "/h/.local/state/culture-agents/core.sock"
