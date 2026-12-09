"""Agent actor adapter: one-shot colleague work (t15)."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone

import pytest

from culture_rules.actors.agent import (
    AgentActorError,
    ColleagueActor,
    parse_task_result,
)
from culture_rules.engine.actorport import (
    COMPLETED,
    FAILED,
    ActorPort,
    InvocationContext,
)

DEADLINE = datetime(2030, 1, 1, tzinfo=timezone.utc)


def ctx(**config) -> InvocationContext:
    return InvocationContext(
        run_id="r1", step_id="s1", kind="action", host="h", config=config, actor="a"
    )


OK_JSON = json.dumps(
    {
        "task_id": "t-1",
        "status": "ok",
        "summary": "did it",
        "changed_files": ["a.py"],
        "branch": "colleague/x",
        "pr_url": None,
        "steps": [],
    }
)


class FakeRunner:
    def __init__(self, stdout=OK_JSON, returncode=0, stderr="", exc=None):
        self.calls = []
        self.stdout, self.returncode, self.stderr, self.exc = stdout, returncode, stderr, exc

    def __call__(self, argv, *, timeout):
        self.calls.append((argv, timeout))
        if self.exc:
            raise self.exc
        return subprocess.CompletedProcess(argv, self.returncode, self.stdout, self.stderr)


def test_implements_actorport():
    assert isinstance(ColleagueActor(runner=FakeRunner()), ActorPort)


def test_parse_task_result_ok_and_error():
    ok = parse_task_result(OK_JSON)
    assert ok["status"] == "ok"
    assert ok["summary"] == "did it"
    assert parse_task_result("noise\n" + OK_JSON + "\n")["task_id"] == "t-1"
    with pytest.raises(AgentActorError):
        parse_task_result("not json")
    no_status = json.dumps({"summary": "no status"})
    with pytest.raises(AgentActorError):
        parse_task_result(no_status)


def test_colleague_argv_exact_no_shell():
    runner = FakeRunner()
    actor = ColleagueActor(repo="/r", engine="vllm-openai", model="qwen", runner=runner)
    res = actor.invoke({"instruction": "fix it"}, "k1", DEADLINE, context=ctx())
    argv, _ = runner.calls[0]
    assert argv == [
        "colleague", "work", "--repo", "/r", "--engine", "vllm-openai",
        "--model", "qwen", "--json", "--", "fix it",
    ]  # fmt: skip
    assert res.outcome == COMPLETED
    assert res.output["summary"] == "did it"
    assert res.output["changed_files"] == ["a.py"]
    assert res.output["branch"] == "colleague/x"


def test_colleague_config_from_context_overrides():
    runner = FakeRunner()
    actor = ColleagueActor(runner=runner)
    actor.invoke(
        {"instruction": "go"},
        "k",
        DEADLINE,
        context=ctx(repo="/x", engine="e", model="m"),
    )
    argv = runner.calls[0][0]
    assert argv[argv.index("--repo") + 1] == "/x"
    assert argv[argv.index("--engine") + 1] == "e"
    assert argv[argv.index("--model") + 1] == "m"


def test_colleague_requires_instruction_and_repo():
    actor = ColleagueActor(runner=FakeRunner())
    res = actor.invoke({}, "k", DEADLINE, context=ctx(repo="/r"))
    assert res.outcome == FAILED
    assert res.retryable is False
    res = actor.invoke({"instruction": "x"}, "k", DEADLINE, context=ctx())
    assert res.outcome == FAILED
    assert res.retryable is False


def test_colleague_error_status_is_failed():
    out = json.dumps({"task_id": "t", "status": "error", "error": "boom"})
    actor = ColleagueActor(repo="/r", runner=FakeRunner(stdout=out, returncode=1))
    res = actor.invoke({"instruction": "x"}, "k", DEADLINE, context=ctx())
    assert res.outcome == FAILED
    assert "boom" in res.error


def test_colleague_unparseable_output_is_failed_with_stderr():
    actor = ColleagueActor(repo="/r", runner=FakeRunner(stdout="", returncode=2, stderr="bad"))
    res = actor.invoke({"instruction": "x"}, "k", DEADLINE, context=ctx())
    assert res.outcome == FAILED
    assert "bad" in res.error


def test_colleague_missing_binary_non_retryable_and_timeout_raises():
    actor = ColleagueActor(repo="/r", runner=FakeRunner(exc=FileNotFoundError("colleague")))
    res = actor.invoke({"instruction": "x"}, "k", DEADLINE, context=ctx())
    assert res.outcome == FAILED
    assert res.retryable is False
    actor = ColleagueActor(
        repo="/r", runner=FakeRunner(exc=subprocess.TimeoutExpired(["colleague"], 1))
    )
    context = ctx()
    with pytest.raises(TimeoutError):  # no ack: the work may have happened
        actor.invoke({"instruction": "x"}, "k", DEADLINE, context=context)


def test_colleague_idempotent_on_key():
    runner = FakeRunner()
    actor = ColleagueActor(repo="/r", runner=runner)
    a = actor.invoke({"instruction": "x"}, "same", DEADLINE, context=ctx())
    b = actor.invoke({"instruction": "x"}, "same", DEADLINE, context=ctx(attempt=2))
    assert len(runner.calls) == 1
    assert a == b
    actor.invoke({"instruction": "x"}, "other", DEADLINE, context=ctx())
    assert len(runner.calls) == 2


def test_colleague_retry_after_a_failure_runs_again():
    runner = FakeRunner(stdout=json.dumps({"task_id": "t", "status": "error", "error": "boom"}))
    actor = ColleagueActor(repo="/r", runner=runner)
    assert actor.invoke({"instruction": "x"}, "same", DEADLINE, context=ctx()).outcome == FAILED
    runner.stdout = OK_JSON
    again = actor.invoke({"instruction": "x"}, "same", DEADLINE, context=ctx(attempt=2))
    assert again.outcome == COMPLETED
    assert len(runner.calls) == 2


def test_colleague_timeout_derived_from_deadline():
    runner = FakeRunner()
    actor = ColleagueActor(
        repo="/r", runner=runner, now=lambda: datetime(2029, 12, 31, 23, 59, 0, tzinfo=timezone.utc)
    )
    actor.invoke({"instruction": "x"}, "k", DEADLINE, context=ctx())
    assert runner.calls[0][1] == pytest.approx(60.0)
