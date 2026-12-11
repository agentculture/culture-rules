"""t11: choosing the run-agent actor per stored actor, and refusing an unpinned one.

* A stored ``agent`` actor with ``agent_id``, ``harness``, ``checkouts`` and ``caller`` builds
  the run-agent actor and one with ``bridge_url`` builds the bridge actor, in one router, and a
  step runs on each (h8); a document with both parameter sets is refused, never guessed.
* A run-agent actor with no machine is refused at save with the field named, and a document
  that reaches dispatch unpinned fails the step with no submit to the core (h21).
"""

from __future__ import annotations

import os
import secrets
import shutil
from datetime import timedelta
from pathlib import Path

import pytest

from culture_rules.actors.agent import BridgeAgentActor, ColleagueActor
from culture_rules.actors.run_agent import RunAgentActor
from culture_rules.engine.actorport import FAILED, InvocationContext
from culture_rules.engine.runs import Executor, step_state
from culture_rules.model.actor import Actor
from culture_rules.model.placement import Placement
from culture_rules.model.validate import validate
from culture_rules.node.actors import (
    ACTORS_COLLECTION,
    ActorRefused,
    ActorRouter,
    default_factories,
)
from culture_rules.store.memory import MemoryStore
from tests.actors.fake_agents_core import FakeAgentsCore, remove_dir, short_socket_dir
from tests.actors.stateful_agents_core import RunBook
from tests.actors.test_bridge_agent import FakeBridge
from tests.engine.run_helpers import (
    Clock,
    FakeActor,
    edge,
    enrol_online,
    machine,
    port,
    rule,
    step,
    workflow,
)

HOST = "thor"
URL = "https://github.com/agentculture/demo"
SHA = "0123456789abcdef0123456789abcdef01234567"
PR = {"instruction": "Add a test", "repo": URL, "head_branch": "feature/x", "head_sha": SHA}
RUNS = "/v1/runs"
BOTH, PLAIN, SRC, WORK, MACHINE, STATUS = "both", "plain", "src", "work", "machine", "status"
BRIDGE_URL = "bridge_url"
POST = "POST"
RUN_ID = "runs-agent"
BRIDGE_ID = "qwen-fixer"
BRIDGE_ADDR = "http://127.0.0.1:8765"
BRIDGE_PARAMS = {"bridge_url": BRIDGE_ADDR, "callback_url": "http://127.0.0.1:9"}


def run_params(socket_path: str | None = None) -> dict:
    params = {
        "agent_id": "thor-culture-agents",
        "harness": "claude-code",
        "checkouts": {URL: "/srv/repos/demo"},
        "caller": "thor-rules",
    }
    if socket_path:
        params["socket_path"] = socket_path
    return params


def agent_doc(actor_id: str, params: dict, machine: str | None = None) -> dict:
    doc = {"id": actor_id, "name": actor_id, "kind": "agent", "params": params}
    if machine:
        doc[MACHINE] = machine
    return doc


def put(store: MemoryStore, doc: dict) -> dict:
    return store.put(ACTORS_COLLECTION, Actor.from_dict(doc, strict=False).to_dict())


def codes(actor_doc: dict) -> list[tuple[str, str]]:
    problems = validate(Actor.from_dict(actor_doc, strict=False))
    return [(p.path, p.code) for p in problems]


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def state_home(monkeypatch):
    """A token directory outside /tmp, reached through the default state directory."""
    base = Path.home() / ".local" / "state"
    base.mkdir(parents=True, exist_ok=True)
    root = Path(os.path.realpath(base)) / f"culture-rules-test-{secrets.token_hex(6)}"
    root.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_STATE_HOME", str(root))
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def fake(clock):
    directory = short_socket_dir()
    core = FakeAgentsCore(directory / "core.sock")
    core.handler = RunBook(clock, known_commits={SHA})
    try:
        yield core
    finally:
        core.close()
        remove_dir(directory)


def one_step_wf(actor_id: str):
    addr = tuple(port(n, "string") for n in PR)
    work = step(
        WORK,
        "actor_task",
        inputs=addr,
        outputs=(port("run_id", "any", required=False),),
        placement=Placement(actor=actor_id),
        timeout_s=3600,
    )
    return workflow(
        (step(SRC, "code", outputs=addr), work), tuple(edge(SRC, n, WORK, n) for n in PR)
    )


def run_step(store, clock, router, actor_id: str) -> dict:
    src = FakeActor(default=lambda inp, ctx: dict(PR) if ctx.step_id == SRC else {})
    enrol_online(store, clock, machine(HOST))
    ex = Executor(store, HOST, router, clock=clock)
    router._ports["*"] = src  # the source step runs on the injected port
    run = ex.start(rule(), one_step_wf(actor_id))
    ex.run_until_idle()
    return step_state(ex.run(run["id"]), WORK)


def router_for(store, clock) -> ActorRouter:
    return ActorRouter(store, factories=default_factories(store), clock=clock)


# -- selection ------------------------------------------------------------------------------


def test_the_new_parameters_build_the_run_agent_actor(store, clock):
    put(store, agent_doc(RUN_ID, run_params(), machine=HOST))
    inner = router_for(store, clock).limited(RUN_ID).inner
    assert isinstance(inner, RunAgentActor)
    assert inner.actor_id == RUN_ID
    assert inner.agent_id == "thor-culture-agents"


def test_bridge_url_builds_the_bridge_actor_and_nothing_builds_colleague_by_mistake(store, clock):
    put(store, agent_doc(BRIDGE_ID, {BRIDGE_URL: BRIDGE_ADDR}))
    put(store, agent_doc(PLAIN, {}))
    router = router_for(store, clock)
    assert isinstance(router.limited(BRIDGE_ID).inner, BridgeAgentActor)
    assert isinstance(router.limited(PLAIN).inner, ColleagueActor)


def test_both_actors_run_a_step_in_one_router(store, clock, fake, state_home):
    put(store, agent_doc(RUN_ID, run_params(str(fake.socket_path)), machine=HOST))
    put(store, agent_doc(BRIDGE_ID, BRIDGE_PARAMS, machine=HOST))
    router = router_for(store, clock)
    bridge = FakeBridge()
    router.limited(BRIDGE_ID).inner._transport = bridge
    router.limited(BRIDGE_ID).inner._clock = clock
    router.limited(RUN_ID).inner._clock = clock  # the test's clock, not the wall clock

    on_run_agent = run_step(store, clock, router, RUN_ID)
    assert on_run_agent[STATUS] == "waiting"
    assert len(fake.seen(POST, RUNS)) == 1
    assert bridge.requests == []

    on_bridge = run_step(store, clock, router, BRIDGE_ID)
    assert on_bridge[STATUS] == "waiting"
    assert len(bridge.requests) == 1
    assert len(fake.seen(POST, RUNS)) == 1


def test_a_document_with_both_parameter_sets_is_refused_at_dispatch_not_guessed(store, clock):
    params = dict(run_params(), bridge_url=BRIDGE_ADDR)
    put(store, agent_doc(BOTH, params, machine=HOST))
    router = router_for(store, clock)
    with pytest.raises(ActorRefused) as refused:
        router.limited(BOTH)
    assert refused.value.code == "run_agent_and_bridge"


def test_a_document_with_both_parameter_sets_is_refused_at_save():
    params = dict(run_params(), bridge_url=BRIDGE_ADDR)
    assert ("params.bridge_url", "run_agent_and_bridge") in codes(
        agent_doc(BOTH, params, machine=HOST)
    )


@pytest.mark.parametrize("missing", ["agent_id", "harness", "checkouts", "caller"])
def test_a_half_configured_actor_is_refused_with_the_missing_field_named(store, clock, missing):
    params = {k: v for k, v in run_params().items() if k != missing}
    doc = agent_doc("half", params, machine=HOST)
    assert (f"params.{missing}", "required") in codes(doc)
    put(store, doc)
    router = router_for(store, clock)
    with pytest.raises(ActorRefused) as refused:
        router.limited("half")
    assert missing in str(refused.value)


def test_a_good_run_agent_actor_and_the_other_kinds_pass_save():
    assert codes(agent_doc(RUN_ID, run_params(), machine=HOST)) == []
    assert codes(agent_doc(BRIDGE_ID, {BRIDGE_URL: BRIDGE_ADDR})) == []
    assert codes(agent_doc(PLAIN, {})) == []


# -- the pin --------------------------------------------------------------------------------


def test_an_unpinned_actor_of_the_new_kind_is_refused_at_save_naming_the_field():
    problems = validate(Actor.from_dict(agent_doc(RUN_ID, run_params()), strict=False))
    (problem,) = problems
    assert problem.path == MACHINE
    assert problem.code == "run_agent_unpinned"
    assert MACHINE in problem.message


def test_an_unpinned_document_at_dispatch_fails_the_step_with_no_submit(
    store, clock, fake, state_home
):
    """Placement by actor already refuses an actor with no machine; the step fails, no submit."""
    put(store, agent_doc(RUN_ID, run_params(str(fake.socket_path))))  # no machine
    state = run_step(store, clock, router_for(store, clock), RUN_ID)
    assert state[STATUS] == "failed"
    assert fake.requests == []


def test_the_router_answers_an_unpinned_document_with_a_failing_port_and_no_submit(
    store, clock, fake, state_home
):
    """The factory's own refusal, for a step that reaches the router without placement."""
    put(store, agent_doc(RUN_ID, run_params(str(fake.socket_path))))  # no machine
    ctx = InvocationContext("wr-1", WORK, "actor_task", HOST, actor=RUN_ID)
    port_ = router_for(store, clock)(ctx)
    result = port_.invoke(PR, "ek-1", clock() + timedelta(hours=1), context=ctx)
    assert result.outcome == FAILED
    assert result.error == "run_agent_unpinned"
    assert result.retryable is False
    assert fake.seen(POST, RUNS) == []
    assert fake.requests == []


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("agent_id", 5),
        ("agent_id", "Not A Mesh Id"),
        ("harness", "Claude Code"),
        ("harness", ["claude-code"]),
        ("caller", "nodash"),
        ("caller", "x" * 40 + "-rules"),
    ],
)
def test_an_identifier_outside_the_control_apis_format_is_refused(store, clock, name, value):
    doc = agent_doc("odd", dict(run_params(), **{name: value}), machine=HOST)
    assert (f"params.{name}", "run_agent_format") in codes(doc)
    put(store, doc)
    router = router_for(store, clock)
    with pytest.raises(ActorRefused) as refused:
        router.limited("odd")
    assert refused.value.code == "run_agent_format"
