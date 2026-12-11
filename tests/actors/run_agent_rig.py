"""A rig for the node hooks of the agent actor that runs a step as a culture-agents run (t12).

One store shared by the nodes, a fake core on a Unix socket with a stateful handler
(:class:`~tests.actors.stateful_agents_core.RunBook`), a token directory outside ``/tmp``, and
an actor document pinned to the example node ``thor``. A node is built over the same store and
the same fake core each time :meth:`Rig.node` is called, so "stopping the node" is dropping one
node object and building a new one, as the restart-safety tests do. Standard library plus
pytest's own fixtures.
"""

from __future__ import annotations

import os
import secrets
import shutil
from datetime import timedelta
from pathlib import Path
from typing import Any

from culture_rules.actors import run_agent as ra
from culture_rules.actors import run_records as rr
from culture_rules.actors.run_tokens import RunTokenStore
from culture_rules.engine.runs import RUNS_COLLECTION, step_state
from culture_rules.machines.probe import ProbeResult
from culture_rules.model.actor import Actor
from culture_rules.model.placement import Placement
from culture_rules.node.daemon import HeartbeatOptions, Node
from culture_rules.store.memory import MemoryStore
from culture_rules.store.port import StoreError
from tests.actors.fake_agents_core import FakeAgentsCore, remove_dir, short_socket_dir
from tests.actors.stateful_agents_core import RunBook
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

HOST, OTHER_HOST = "thor", "spark"
ACTOR_ID = "runs-agent"
URL = "https://github.com/agentculture/demo"
CHECKOUT = "/srv/repos/demo"
SHA = "0123456789abcdef0123456789abcdef01234567"
COMMIT = "3f2a9c1e0b7d4a5f6e8c9b0a1d2e3f4a5b6c7d8e"
AGENT = "thor-culture-agents"
HARNESS = "claude-code"
CALLER_ID = "thor-rules"
WORK, SRC = "work", "src"
KIND = "actor_task"
AGENT_KIND = "agent"
PR = {"instruction": "Add a test for the empty input", "repo": URL, "head_sha": SHA}
OUT_NAMES = ("run_id", "state", "final_message", "branch", "commits")
BEATS = HeartbeatOptions(
    probe=lambda: ProbeResult(tools={}), load_reader=lambda: {}, engine_version="test"
)


def make_state_dir() -> Path:
    """A token state directory outside /tmp (pytest's tmp_path lives there, which is refused)."""
    base = Path.home() / ".local" / "state"
    base.mkdir(parents=True, exist_ok=True)
    root = Path(os.path.realpath(base)) / f"culture-rules-test-{secrets.token_hex(6)}"
    root.mkdir(mode=0o700)
    return root


class DownStore:
    """The node's view of the store, which a test can make unreachable (``down = True``):
    every call then raises :class:`StoreError`, as a replica set with no primary does."""

    def __init__(self, inner: MemoryStore) -> None:
        self._inner = inner
        self.down = False

    def __getattr__(self, name: str) -> Any:
        target = getattr(self._inner, name)
        if not callable(target):
            return target

        def call(*args: Any, **kwargs: Any) -> Any:
            if self.down:
                raise StoreError("no primary: the store does not answer")
            return target(*args, **kwargs)

        return call


class Rig:
    """The store, the fake core, the token directory and a way to build nodes."""

    def __init__(self) -> None:
        self.clock = Clock()
        self.base = MemoryStore(clock=self.clock)
        self.store = DownStore(self.base)
        enrol_online(self.base, self.clock, machine(HOST), machine(OTHER_HOST))
        self.socket_dir = short_socket_dir()
        self.fake = FakeAgentsCore(self.socket_dir / "core.sock")
        self.book = RunBook(self.clock, known_commits={SHA})
        self.fake.handler = self.book
        self.state_dir = make_state_dir()
        self.tokens = RunTokenStore(self.state_dir)
        self.adapters: list[ra.RunAgentActor] = []
        self.put_actor()

    def close(self) -> None:
        self.fake.close()
        remove_dir(self.socket_dir)
        shutil.rmtree(self.state_dir, ignore_errors=True)

    # -- parts -------------------------------------------------------------------------

    def client(self, caller: dict[str, str] | None = None) -> ra.BoundedControlClient:
        return ra.BoundedControlClient(
            caller or {"kind": AGENT_KIND, "id": CALLER_ID},
            path=str(self.fake.socket_path),
            timeout=0.3,
            pause=0.0,
        )

    def put_actor(self, machine_name: str | None = HOST, actor_id: str = ACTOR_ID) -> None:
        params = {
            "agent_id": AGENT,
            "harness": HARNESS,
            "checkouts": {URL: CHECKOUT},
            "caller": CALLER_ID,
        }
        doc = Actor(
            id=actor_id, name=actor_id, kind=AGENT_KIND, machine=machine_name, params=params
        ).to_dict()
        self.base.put("actors", doc)

    def factory(self, actor: Actor) -> ra.RunAgentActor:
        """What t11's factory builds for the new actor, with the rig's client and tokens."""
        adapter = ra.RunAgentActor(
            self.store,
            agent_id=actor.params["agent_id"],
            harness=actor.params["harness"],
            checkouts=actor.params["checkouts"],
            caller=actor.params["caller"],
            actor_id=actor.id,
            client=self.client(),
            tokens=self.tokens,
            clock=self.clock,
        )
        self.adapters.append(adapter)
        return adapter

    def node(self, host: str = HOST, **kw: Any) -> Node:
        source = FakeActor(default=lambda inp, ctx: dict(PR) if ctx.step_id == SRC else {})
        options: dict[str, Any] = {
            "actors": {"*": source},
            "adapters": {AGENT_KIND: self.factory},
            "clock": self.clock,
            "heartbeat_options": BEATS,
        }
        options.update(kw)
        node = Node(self.store, host, **options)
        node.start()
        return node

    # -- a workflow --------------------------------------------------------------------

    def start(self, node: Node, **kw: Any) -> str:
        """:meth:`begin` and one node cycle; the run id."""
        run_id = self.begin(node, **kw)
        node.run_once()
        return run_id

    def begin(
        self,
        node: Node,
        *,
        timeout_s: float = 3600,
        retry: Any = None,
        run_id: str | None = None,
        config: dict[str, Any] | None = None,
    ) -> str:
        """Start src -> work (the new actor, placed by actor), with no cycle; the run id."""
        addr = tuple(port(n, "string") for n in PR)
        outs = tuple(port(n, "any", required=False) for n in OUT_NAMES)
        work = step(
            WORK,
            KIND,
            inputs=addr,
            outputs=outs,
            timeout_s=timeout_s,
            retry=retry,
            config=config,
            placement=Placement(actor=ACTOR_ID),
        )
        src = step(SRC, "code", outputs=addr)
        wf = workflow((src, work), tuple(edge(SRC, n, WORK, n) for n in PR))
        return node.executor.start(rule(), wf, run_id=run_id)["id"]

    # -- reads -------------------------------------------------------------------------

    def run(self, run_id: str) -> dict[str, Any]:
        return self.base.get(RUNS_COLLECTION, run_id)

    def work(self, run_id: str) -> dict[str, Any]:
        return step_state(self.run(run_id), WORK)

    def deliveries(self, run_id: str) -> int:
        history = self.run(run_id)["history"]
        return sum(1 for h in history if h["step"] == WORK and h["event"].startswith("delivered"))

    def records(self) -> list[dict[str, Any]]:
        return self.base.find(rr.AGENT_RUN_RECORDS)

    def record(self) -> dict[str, Any]:
        (record,) = self.records()
        return record

    def agent_run(self) -> str:
        (agent_run,) = self.book.runs
        return agent_run

    def shows(self, agent_run: str) -> int:
        return len(self.fake.seen("GET", f"/v1/runs/{agent_run}"))

    def cancels(self, agent_run: str) -> list[dict[str, Any]]:
        return self.fake.seen("POST", f"/v1/runs/{agent_run}/cancel")

    def advance(self, seconds: float) -> None:
        self.clock.advance(seconds)

    def lease_lapses(self) -> None:
        """Past the executor's claim lease, so a new node resumes a step the old one held."""
        self.clock.advance(timedelta(seconds=31).total_seconds())
