"""t10: the agent actor that runs a step as a culture-agents run (c2, h2, c4, h4, c13, h11, c30,
h22, c32, h24).

The core is a fake on a Unix socket (``FakeAgentsCore``) with a stateful handler
(``RunBook``) answering from the cited contract fixtures. The tests play the node's wait hook
(t12) by calling :func:`deliver_record` for each open record, as the bridge actor's tests call
``redeliver_bridge``.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import shutil
from datetime import timedelta
from pathlib import Path

import pytest

from culture_rules.actors import run_agent as ra
from culture_rules.actors import run_records as rr
from culture_rules.actors.run_mapping import DEADLINE_MARGIN_S
from culture_rules.actors.run_tokens import RunTokenStore
from culture_rules.engine.actorport import (
    ACCEPTED,
    BLOCKED,
    FAILED,
    OUTCOMES,
    ActorPort,
    InvocationContext,
)
from culture_rules.engine.runs import BLOCKED_RETRY_S, Executor, step_state
from culture_rules.model.common import RetryPolicy
from culture_rules.store.memory import MemoryStore
from tests.actors.agents_contract import errors_for, fixture
from tests.actors.fake_agents_core import FakeAgentsCore, remove_dir, short_socket_dir
from tests.actors.stateful_agents_core import RunBook
from tests.engine.run_helpers import Clock, FakeActor, edge, port, rule, step, workflow

RUN_ID_NAME, STATE_NAME, REPO_NAME = "run_id", "state", "repo"
URL = "https://github.com/agentculture/demo"
CHECKOUT = "/srv/repos/demo"
SHA = "0123456789abcdef0123456789abcdef01234567"
OTHER_SHA = "fedcba9876543210fedcba9876543210fedcba98"
COMMIT = "3f2a9c1e0b7d4a5f6e8c9b0a1d2e3f4a5b6c7d8e"
AGENT = "thor-culture-agents"
HARNESS = "claude-code"
CALLER_ID = "thor-rules"
HOST = "thor"
WORK = "work"
RUNS = "/v1/runs"
POST = "POST"
SUBMIT_TARGET = "control-action.json#/$defs/submit_request"
INSTRUCTION = "Add a test for the empty input"
PR = {"instruction": INSTRUCTION, REPO_NAME: URL, "head_sha": SHA}
OUT_NAMES = (RUN_ID_NAME, STATE_NAME, "final_message", "branch", "commits")
STATUS = "status"
WAITING = "waiting"
STATE = "state"
DEADLINE = "deadline"
ERROR = "error"
MESSAGE = "message"
AGENT_RUN_ID = "agent_run_id"
EK = "ek-1"
WR = "wr-1"
SUCCEEDED = "succeeded"
FAILED_STATUS = "failed"
TERMINAL_STATE = "terminal_state"
KIND = "actor_task"
SRC = "src"
BODY = "body"
ATTEMPT = "attempt"
RUN_ID = "run_id"
REPO = "repo"
KEY_FIELD = "idempotency_key"


# -- fixtures ------------------------------------------------------------------------------


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def state_dir():
    """A state directory outside /tmp (pytest's tmp_path lives there, which is refused)."""
    base = Path.home() / ".local" / STATE
    base.mkdir(parents=True, exist_ok=True)
    root = Path(os.path.realpath(base)) / f"culture-rules-test-{secrets.token_hex(6)}"
    root.mkdir(mode=0o700)
    yield root
    shutil.rmtree(root, ignore_errors=True)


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
def book(fake, clock) -> RunBook:
    runs = RunBook(clock, known_commits={SHA})
    fake.handler = runs
    return runs


@pytest.fixture
def client(fake):
    caller = {"kind": "agent", "id": CALLER_ID}
    return ra.BoundedControlClient(caller, path=str(fake.socket_path), timeout=0.3, pause=0.0)


@pytest.fixture
def tokens(state_dir) -> RunTokenStore:
    return RunTokenStore(state_dir)


def make_actor(store, clock, client, tokens) -> ra.RunAgentActor:
    return ra.RunAgentActor(
        store,
        agent_id=AGENT,
        harness=HARNESS,
        checkouts={URL: CHECKOUT},
        caller=CALLER_ID,
        actor_id="runs-agent",
        client=client,
        tokens=tokens,
        clock=clock,
    )


@pytest.fixture
def actor(store, clock, client, tokens, book) -> ra.RunAgentActor:
    del book  # the core must be stateful before the actor talks to it
    return make_actor(store, clock, client, tokens)


def run_wf(*, timeout_s=3600, retry=None, config=None, head_sha=SHA):
    """src (emits the instruction, repo and commit) -> work (this actor)."""
    pr = dict(PR, head_sha=head_sha)
    addr = tuple(port(n, "string") for n in pr)
    outs = tuple(port(n, "any", required=False) for n in OUT_NAMES)
    work = step(
        WORK,
        KIND,
        inputs=addr,
        outputs=outs,
        timeout_s=timeout_s,
        retry=retry,
        config=config,
    )
    src = step(SRC, "code", outputs=addr)
    return workflow((src, work), tuple(edge(SRC, n, WORK, n) for n in pr)), pr


def start(store, clock, actor, **kw):
    wf, pr = run_wf(**kw)
    src = FakeActor(default=lambda inp, ctx: dict(pr) if ctx.step_id == SRC else {})
    ex = Executor(store, HOST, {KIND: actor, "*": src}, clock=clock)
    run = ex.start(rule(), wf)
    ex.run_until_idle()
    return ex, run["id"]


def work_state(store, run_id):
    return step_state(store.get("runs", run_id), WORK)


def wait_hook(store, ex, client, tokens) -> int:
    """What the node's wait hook (t12) does each cycle: deliver every open record."""
    return sum(
        1
        for record in rr.list_open(store, HOST)
        if ra.deliver_record(store, ex, client, tokens, record)
    )


def deliveries(store, run_id) -> int:
    history = store.get("runs", run_id)["history"]
    return sum(1 for h in history if h["step"] == WORK and h["event"].startswith("delivered"))


def submits(fake):
    return fake.seen(POST, RUNS)


def the_record(store):
    (record,) = store.find(rr.AGENT_RUN_RECORDS)
    return record


def ctx(run_id=WR, attempt=1, config=None) -> InvocationContext:
    return InvocationContext(run_id, WORK, KIND, HOST, attempt, None, config or {})


# -- invoke: the submit --------------------------------------------------------------------


def test_the_actor_is_an_actor_port_that_supports_the_idempotency_key(actor) -> None:
    assert isinstance(actor, ActorPort)
    assert actor.supports_idempotency_key is True


def test_invoke_submits_once_and_the_step_waits(store, clock, actor, fake, book) -> None:
    _ex, run_id = start(store, clock, actor)
    assert work_state(store, run_id)[STATUS] == WAITING
    assert len(submits(fake)) == 1
    assert len(book.runs) == 1


def test_the_submit_carries_key_caller_reference_deadline_and_base_commit(
    store, clock, actor, fake
) -> None:
    _ex, run_id = start(store, clock, actor)
    body = submits(fake)[0][BODY]
    assert errors_for(SUBMIT_TARGET, body) == []
    assert body[KEY_FIELD] == ra.submit_key(run_id, WORK, 1)
    assert body["caller_ref"] == {
        "scheme": ra.CALLER_REF_SCHEME,
        "values": {"workflow_run": run_id, "step": WORK, ATTEMPT: "1"},
    }
    step_deadline = clock() + timedelta(seconds=3600)
    expected = step_deadline - timedelta(seconds=DEADLINE_MARGIN_S)
    assert body[DEADLINE] == expected.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert body["base_commit"] == SHA
    assert body[REPO] == CHECKOUT
    assert body["caller"] == {"kind": "agent", "id": CALLER_ID}
    assert (body["agent_id"], body["harness"]) == (AGENT, HARNESS)
    assert body["task"] == INSTRUCTION


def test_the_key_is_stable_per_attempt_and_inside_the_contract() -> None:
    key = ra.submit_key(WR, WORK, 1)
    assert key == ra.submit_key(WR, WORK, 1)
    assert key != ra.submit_key(WR, WORK, 2)
    assert key != ra.submit_key("wr-2", WORK, 1)
    assert errors_for("common.json#/$defs/idempotency_key", key) == []


def test_invoke_writes_the_record_keeps_the_token_and_returns_accepted(
    store, clock, actor, book, tokens
) -> None:
    result = actor.invoke(PR, EK, clock() + timedelta(hours=1), context=ctx())
    assert result.outcome == ACCEPTED
    record = the_record(store)
    (agent_run,) = book.runs
    assert record[AGENT_RUN_ID] == agent_run
    assert record[STATUS] == rr.SUBMITTED
    assert record["step_key"] == EK
    assert tokens.read(agent_run) == book.tokens[agent_run]


def test_invoke_never_returns_completed(clock, actor, book) -> None:
    deadline = clock() + timedelta(hours=1)
    actor.invoke(PR, EK, deadline, context=ctx())
    (agent_run,) = book.runs
    book.finish(agent_run, SUCCEEDED, commits=[COMMIT])
    again = actor.invoke(PR, EK, deadline, context=ctx())
    assert again.outcome == ACCEPTED
    assert len(book.runs) == 1


def test_the_token_is_in_no_store_document_and_no_log_line(
    store, clock, actor, book, caplog
) -> None:
    caplog.set_level(logging.DEBUG)
    actor.invoke(PR, EK, clock() + timedelta(hours=1), context=ctx())
    (token,) = book.tokens.values()
    dumped = json.dumps(store.find(rr.AGENT_RUN_RECORDS), default=str)
    assert token not in dumped
    assert token not in caplog.text


# -- a lost answer and an unknown outcome take effect once (c4, h4) -------------------------


def test_a_lost_answer_is_repeated_and_gives_one_run_and_one_step_advance(
    store, clock, actor, fake, book, client, tokens
) -> None:
    fake.post_stalls = [0.8]  # the first submit takes effect; its answer comes too late
    ex, run_id = start(store, clock, actor)
    posts = submits(fake)
    assert len(posts) == 2
    assert posts[0][BODY] == posts[1][BODY]
    assert len(book.runs) == 1
    (agent_run,) = book.runs
    book.finish(agent_run, SUCCEEDED, commits=[COMMIT])
    assert wait_hook(store, ex, client, tokens) == 1
    assert wait_hook(store, ex, client, tokens) == 0
    assert deliveries(store, run_id) == 1
    assert work_state(store, run_id)[STATUS] == SUCCEEDED


def test_an_unknown_outcome_blocks_then_the_same_attempt_replays_the_first_run(
    store, clock, actor, fake, book, client, tokens
) -> None:
    fake.post_stalls = [0.5] * 3  # every keyed attempt takes effect and loses its answer
    ex, run_id = start(store, clock, actor)
    st = work_state(store, run_id)
    assert st[STATUS] == "blocked"
    assert len(book.runs) == 1
    assert the_record(store)[AGENT_RUN_ID] is None
    clock.advance(BLOCKED_RETRY_S + 1)  # the step's deadline moves; the run's must not
    ex.run_until_idle()
    st = work_state(store, run_id)
    assert st[STATUS] == WAITING
    assert st[ATTEMPT] == 1
    assert len(book.runs) == 1
    bodies = [p[BODY] for p in submits(fake)]
    assert all(b == bodies[0] for b in bodies)
    (agent_run,) = book.runs
    assert the_record(store)[AGENT_RUN_ID] == agent_run
    book.finish(agent_run, SUCCEEDED, commits=[COMMIT])
    assert wait_hook(store, ex, client, tokens) == 1
    assert deliveries(store, run_id) == 1


def test_a_replay_has_no_token_so_the_node_cancels_as_the_sockets_owner(
    store, clock, actor, fake, book, client, tokens
) -> None:
    fake.post_stalls = [0.5] * 3
    first = actor.invoke(PR, EK, clock() + timedelta(hours=1), context=ctx())
    assert first.outcome == BLOCKED
    restarted = make_actor(store, clock, client, tokens)  # a node restart: a new instance
    again = restarted.invoke(PR, EK, clock() + timedelta(hours=2), context=ctx())
    assert again.outcome == ACCEPTED
    record = the_record(store)
    (agent_run,) = book.runs
    assert record[AGENT_RUN_ID] == agent_run
    assert tokens.read(agent_run) is None
    assert ra.cancel_record(client, tokens, record) == ra.SENT_WITHOUT_TOKEN
    (cancel,) = book.cancels
    assert cancel["without_token"] is True
    assert "run_token" not in cancel
    assert cancel[KEY_FIELD] == ra.cancel_key(record)


def test_an_unusable_token_file_also_cancels_as_the_sockets_owner(
    store, clock, actor, book, client, tokens
) -> None:
    actor.invoke(PR, EK, clock() + timedelta(hours=1), context=ctx())
    (agent_run,) = book.runs
    tokens.path_for(agent_run).chmod(0o644)  # not 0600: refused by the token store
    assert ra.cancel_record(client, tokens, the_record(store)) == ra.SENT_WITHOUT_TOKEN
    (cancel,) = book.cancels
    assert cancel["without_token"] is True


class Died(BaseException):
    """The node process dying (not an ordinary exception)."""


def test_a_node_dying_between_the_token_and_the_run_id_loses_nothing(
    store, clock, actor, book, client, tokens, monkeypatch
) -> None:
    real = rr.set_agent_run_id

    def die(*_args, **_kwargs):
        raise Died

    monkeypatch.setattr(rr, "set_agent_run_id", die)
    deadline = clock() + timedelta(hours=1)
    context = ctx()
    with pytest.raises(Died):
        actor.invoke(PR, EK, deadline, context=context)
    assert the_record(store)[AGENT_RUN_ID] is None
    monkeypatch.setattr(rr, "set_agent_run_id", real)
    restarted = make_actor(store, clock, client, tokens)
    assert restarted.invoke(PR, EK, deadline, context=ctx()).outcome == ACCEPTED
    (agent_run,) = book.runs
    record = the_record(store)
    assert record[AGENT_RUN_ID] == agent_run
    assert ra.cancel_record(client, tokens, record, reason="step over") == ra.SENT
    assert len(book.cancels) == 1


def test_a_record_with_no_run_id_left_before_the_submit_submits_once(
    store, clock, actor, book
) -> None:
    rr.write_record(store, run_id=WR, step_id=WORK, attempt=1, actor="a", machine=HOST)
    result = actor.invoke(PR, EK, clock() + timedelta(hours=1), context=ctx())
    assert result.outcome == ACCEPTED
    assert len(book.runs) == 1


def test_a_repeat_sends_the_first_deadline_not_a_new_one(clock, actor, fake) -> None:
    fake.post_stalls = [0.5] * 3
    actor.invoke(PR, EK, clock() + timedelta(hours=1), context=ctx())
    clock.advance(30)
    actor.invoke(PR, EK, clock() + timedelta(hours=1), context=ctx())
    deadlines = {p[BODY][DEADLINE] for p in submits(fake)}
    assert len(deadlines) == 1


# -- the commit must be in the checkout (c30, h22) ------------------------------------------


def test_a_commit_not_in_the_checkout_fails_the_step_once(store, clock, actor, fake, book) -> None:
    retry = RetryPolicy(max_attempts=3, backoff_s=0.0)
    _ex, run_id = start(store, clock, actor, retry=retry, head_sha=OTHER_SHA)
    st = work_state(store, run_id)
    assert st[STATUS] == FAILED_STATUS
    assert st[ATTEMPT] == 1
    assert OTHER_SHA in st[ERROR][MESSAGE]
    assert CHECKOUT in st[ERROR][MESSAGE]
    assert len(submits(fake)) == 1
    assert book.runs == {}
    assert the_record(store)[TERMINAL_STATE] == ra.NOT_SUBMITTED


@pytest.mark.parametrize("sha", ["abc1234", "", "0123456789ABCDEF0123456789ABCDEF0123456X"])
def test_a_commit_that_is_not_a_full_commit_id_is_refused_before_a_submit(
    clock, actor, fake, sha
) -> None:
    result = actor.invoke(dict(PR, head_sha=sha), EK, clock() + timedelta(hours=1), context=ctx())
    assert result.outcome == FAILED
    assert result.retryable is False
    assert submits(fake) == []


# -- deadlines (c13, h11, c32, h24) ---------------------------------------------------------


@pytest.mark.parametrize("left_s", [-1, 0, DEADLINE_MARGIN_S - 1])
def test_a_deadline_passed_or_inside_the_margin_is_refused_before_a_submit(
    store, clock, actor, fake, left_s
) -> None:
    result = actor.invoke(PR, EK, clock() + timedelta(seconds=left_s), context=ctx())
    assert result.outcome == FAILED
    assert result.retryable is False
    assert submits(fake) == []
    assert store.find(rr.AGENT_RUN_RECORDS) == []


def test_a_short_timeout_ends_with_the_runs_timed_out_state_and_its_commits(
    store, clock, actor, book, client, tokens
) -> None:
    timeout_s = DEADLINE_MARGIN_S + 60
    step_deadline = clock() + timedelta(seconds=timeout_s)
    ex, run_id = start(store, clock, actor, timeout_s=timeout_s, retry=RetryPolicy())
    (agent_run,) = book.runs
    book.set_running(agent_run)
    book.commits[agent_run] = [COMMIT]
    clock.advance(timeout_s - DEADLINE_MARGIN_S)  # the run's deadline, by the core's clock
    assert clock() < step_deadline  # the step's own deadline has not come
    assert wait_hook(store, ex, client, tokens) == 1
    st = work_state(store, run_id)
    assert st[STATUS] == FAILED_STATUS
    assert st[ERROR]["code"] == "actor_failed"  # the run's end, not culture-rules' timeout
    assert st[ERROR][MESSAGE].startswith("timed_out:")
    assert COMMIT in st[ERROR][MESSAGE]
    assert f"runs/{agent_run}" in st[ERROR][MESSAGE]
    assert book.runs[agent_run][STATE] == "timed_out"
    assert the_record(store)[TERMINAL_STATE] == "timed_out"
    assert tokens.read(agent_run) is None


def test_the_margin_is_one_named_constant() -> None:
    assert DEADLINE_MARGIN_S == 60


# -- the wait path: outputs, mapping, no invented state -------------------------------------


def test_a_succeeded_run_completes_the_step_with_the_five_outputs(
    store, clock, actor, book, client, tokens
) -> None:
    ex, run_id = start(store, clock, actor)
    (agent_run,) = book.runs
    book.finish(agent_run, SUCCEEDED, commits=[COMMIT], final_message="Done.")
    assert wait_hook(store, ex, client, tokens) == 1
    st = work_state(store, run_id)
    assert st[STATUS] == SUCCEEDED
    assert st["outputs"] == {
        RUN_ID: agent_run,
        STATE: SUCCEEDED,
        "final_message": "Done.",
        "branch": f"runs/{agent_run}",
        "commits": [COMMIT],
    }
    assert errors_for("run.json#/$defs/run_result", book.results[agent_run]) == []


def test_require_commit_fails_a_succeeded_run_with_no_commit(
    store, clock, actor, book, client, tokens
) -> None:
    ex, run_id = start(store, clock, actor, config={"require_commit": True})
    (agent_run,) = book.runs
    book.finish(agent_run, SUCCEEDED)
    wait_hook(store, ex, client, tokens)
    st = work_state(store, run_id)
    assert st[STATUS] == FAILED_STATUS
    assert st[ERROR][MESSAGE].startswith("no_commit:")


def test_an_active_run_or_a_silent_core_changes_nothing(
    store, clock, actor, fake, book, client, tokens
) -> None:
    ex, run_id = start(store, clock, actor)
    assert wait_hook(store, ex, client, tokens) == 0  # queued
    fake.stop()
    assert wait_hook(store, ex, client, tokens) == 0  # no core
    fake.start()
    assert work_state(store, run_id)[STATUS] == WAITING
    assert the_record(store)[STATUS] == rr.SUBMITTED
    assert len(book.runs) == 1


def test_a_run_the_core_no_longer_has_fails_the_step(
    store, clock, actor, book, client, tokens
) -> None:
    ex, run_id = start(store, clock, actor)
    book.runs.clear()
    assert wait_hook(store, ex, client, tokens) == 1
    st = work_state(store, run_id)
    assert st[STATUS] == FAILED_STATUS
    assert st[ERROR][MESSAGE].startswith("not_found:")
    assert the_record(store)[TERMINAL_STATE] == "refused:not_found"


def test_read_outcome_without_a_run_id_is_none(client) -> None:
    assert ra.read_outcome(client, {"id": "arr_x", AGENT_RUN_ID: None}) is None


def test_the_executor_key_falls_back_to_the_run_and_step() -> None:
    from culture_rules.engine.claims import idempotency_key

    record = {RUN_ID: WR, "step_id": WORK}
    assert ra.executor_key(record) == idempotency_key(WR, WORK)


# -- submit refusals ------------------------------------------------------------------------


def test_a_limit_reached_blocks_and_lets_the_repeat_send_a_new_deadline(
    store, clock, actor, fake
) -> None:
    fake.handler = None
    fake.respond("POST /v1/runs", 429, fixture(ERROR, "root.limit-reached"))
    result = actor.invoke(PR, EK, clock() + timedelta(hours=1), context=ctx())
    assert result.outcome == BLOCKED
    record = the_record(store)
    assert record[DEADLINE] is None
    assert record[STATUS] == rr.SUBMITTING


def test_a_denied_submit_fails_the_step_and_closes_the_record(store, clock, actor, fake) -> None:
    fake.handler = None
    fake.respond("POST /v1/runs", 403, fixture(ERROR, "root.denied"))
    result = actor.invoke(PR, EK, clock() + timedelta(hours=1), context=ctx())
    assert result.outcome == FAILED
    assert result.retryable is False
    assert result.error.startswith("denied:")
    assert the_record(store)[TERMINAL_STATE] == ra.NOT_SUBMITTED


def test_a_core_that_is_down_blocks_the_step(store, clock, actor, fake) -> None:
    fake.stop()
    result = actor.invoke(PR, EK, clock() + timedelta(hours=1), context=ctx())
    assert result.outcome == BLOCKED
    assert the_record(store)[STATUS] == rr.SUBMITTING


@pytest.mark.parametrize(
    ("inputs", "config"),
    [
        (dict(PR, model="x"), {}),
        (PR, {"sandbox": "operate"}),
        (dict(PR, repo="https://example.invalid/other"), {}),
        ({REPO: URL, "head_sha": SHA}, {}),
        (PR, {"require_commit": "yes"}),
    ],
)
def test_a_step_the_actor_cannot_run_is_refused_before_a_submit(
    store, clock, actor, fake, inputs, config
) -> None:
    result = actor.invoke(inputs, EK, clock() + timedelta(hours=1), context=ctx(config=config))
    assert result.outcome == FAILED
    assert result.retryable is False
    assert submits(fake) == []
    assert store.find(rr.AGENT_RUN_RECORDS) == []


# -- cancel ---------------------------------------------------------------------------------


def test_cancel_sends_the_kept_token_with_a_stable_key(store, clock, actor, book):
    actor.invoke(PR, EK, clock() + timedelta(hours=1), context=ctx())
    record = the_record(store)
    assert actor.cancel_run(record) == ra.SENT
    assert actor.cancel_run(record) == ra.SENT
    (agent_run,) = book.runs
    keys = {c[KEY_FIELD] for c in book.cancels}
    assert keys == {ra.cancel_key(record)}
    assert all(c["run_token"] == book.tokens[agent_run] for c in book.cancels)


def test_cancel_without_a_run_or_a_core(store, clock, actor, fake, client, tokens) -> None:
    assert ra.cancel_record(client, tokens, {"id": "arr_x", AGENT_RUN_ID: None}) == ra.NO_RUN
    actor.invoke(PR, EK, clock() + timedelta(hours=1), context=ctx())
    fake.stop()
    assert ra.cancel_record(client, tokens, the_record(store)) == ra.UNREACHABLE


def test_a_cancel_the_core_refuses_names_the_code(store, clock, actor, book, client, tokens):
    actor.invoke(PR, EK, clock() + timedelta(hours=1), context=ctx())
    (agent_run,) = book.runs
    tokens.save(agent_run, secrets.token_urlsafe(32))  # not the run's token
    assert ra.cancel_record(client, tokens, the_record(store)) == "refused:denied"


# -- the seam is unchanged (h2) -------------------------------------------------------------


def test_the_actor_port_outcomes_are_unchanged() -> None:
    assert OUTCOMES == (ACCEPTED, "completed", FAILED, BLOCKED)
