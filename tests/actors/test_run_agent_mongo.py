"""The run-agent actor's deadlines and its record against the real MongoDB store.

Marker ``mongo``: the store is the repo's disposable replica set in docker
(``tests/store/mongo_rig.py``, through ``tests/store/test_mongo.py``); the tests skip when
docker, openssl or the ``mongo:8.0`` image is not available, as every Mongo-backed suite here
does. The core is the fake on a Unix socket with the stateful ``RunBook``.

What runs on the real store: a step deadline already past (or inside the margin) is refused
before any record or submit; an attempt whose first run deadline passed while the step was
blocked ends by the unknown-outcome rule, with the record written, updated and closed through
the real ``update_if`` and ``mark_terminal``; and the record is durably in the store when the
submit reaches the core.
"""

from __future__ import annotations

import shutil
from datetime import timedelta

import pytest

from culture_rules.actors import run_agent as ra
from culture_rules.actors import run_records as rr
from culture_rules.actors.run_mapping import DEADLINE_MARGIN_S
from culture_rules.actors.run_tokens import RunTokenStore
from culture_rules.engine.actorport import ACCEPTED, BLOCKED, FAILED, InvocationContext
from tests.actors.fake_agents_core import FakeAgentsCore, remove_dir, short_socket_dir
from tests.actors.run_agent_rig import (
    AGENT,
    CALLER_ID,
    CHECKOUT,
    HARNESS,
    HOST,
    KIND,
    PR,
    SHA,
    URL,
    WORK,
    make_state_dir,
)
from tests.actors.stateful_agents_core import RunBook
from tests.engine.run_helpers import Clock

pytest.importorskip("pymongo", reason="pymongo (culture-rules[store]) is not installed")
_mongo_tests = pytest.importorskip("tests.store.test_mongo", reason="Mongo binding missing")

pytestmark = pytest.mark.mongo

POST, RUNS = "POST", "/v1/runs"
STATUS = "status"
WR = "wr-mongo"


@pytest.fixture
def mongo_store():
    _mongo_tests.get_rig()  # skips when docker / the image is unavailable
    store = _mongo_tests.TestMongoStore().make_store()
    yield store
    _mongo_tests._release_stores()


@pytest.fixture
def clock() -> Clock:
    return Clock()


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


@pytest.fixture
def tokens():
    root = make_state_dir()
    yield RunTokenStore(root)
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def actor(mongo_store, clock, fake, tokens) -> ra.RunAgentActor:
    client = ra.BoundedControlClient(
        {"kind": "agent", "id": CALLER_ID}, path=str(fake.socket_path), timeout=0.3, pause=0.0
    )
    return ra.RunAgentActor(
        mongo_store,
        agent_id=AGENT,
        harness=HARNESS,
        checkouts={URL: CHECKOUT},
        caller=CALLER_ID,
        actor_id="runs-agent",
        client=client,
        tokens=tokens,
        clock=clock,
    )


def ctx() -> InvocationContext:
    return InvocationContext(WR, WORK, KIND, HOST, 1, None, {})


def records(store) -> list[dict]:
    return store.find(rr.AGENT_RUN_RECORDS)


@pytest.mark.parametrize("left_s", [-1, 0, DEADLINE_MARGIN_S - 1])
def test_a_step_deadline_past_or_inside_the_margin_writes_nothing(
    mongo_store, clock, actor, fake, left_s
) -> None:
    result = actor.invoke(dict(PR), "ek", clock() + timedelta(seconds=left_s), context=ctx())
    assert result.outcome == FAILED
    assert result.retryable is False
    assert fake.seen(POST, RUNS) == []
    assert records(mongo_store) == []


def test_a_first_run_deadline_past_with_the_core_never_reached(
    mongo_store, clock, actor, fake
) -> None:
    fake.stop()
    first = actor.invoke(dict(PR), "ek", clock() + timedelta(seconds=600), context=ctx())
    assert first.outcome == BLOCKED
    (record,) = records(mongo_store)
    assert record["submit_may_have_reached"] is False
    assert isinstance(record["deadline"], str)
    clock.advance(600 - DEADLINE_MARGIN_S + 1)
    again = actor.invoke(dict(PR), "ek", clock() + timedelta(seconds=600), context=ctx())
    assert again.outcome == FAILED
    assert again.retryable is True
    assert again.error.startswith("core_unreachable:")
    (closed,) = records(mongo_store)
    assert closed[STATUS] == rr.TERMINAL
    assert closed["terminal_state"] == ra.NOT_SUBMITTED


def test_a_first_run_deadline_past_after_lost_answers(mongo_store, clock, actor, fake) -> None:
    fake.post_stalls = [0.5] * 3  # the run is made; every answer is lost
    first = actor.invoke(dict(PR), "ek", clock() + timedelta(seconds=600), context=ctx())
    assert first.outcome == BLOCKED
    clock.advance(600 - DEADLINE_MARGIN_S + 1)
    again = actor.invoke(dict(PR), "ek", clock() + timedelta(seconds=600), context=ctx())
    assert again.outcome == FAILED
    assert again.retryable is False  # a run may exist and the step is not idempotent
    assert len(fake.seen(POST, RUNS)) == 3  # nothing was submitted again
    (record,) = records(mongo_store)
    assert record[STATUS] == rr.SUBMITTING  # the cancel hook closes it once the attempt is over
    assert record["submit_may_have_reached"] is True


def test_the_record_is_in_mongo_when_the_submit_reaches_the_core(
    mongo_store, clock, actor, fake
) -> None:
    seen: list[list[dict]] = []
    book = fake.handler

    def handler(method, path, body):
        if method == POST and path == RUNS:
            seen.append(records(mongo_store))
        return book(method, path, body)

    fake.handler = handler
    result = actor.invoke(dict(PR), "ek", clock() + timedelta(hours=1), context=ctx())
    assert result.outcome == ACCEPTED
    ((record,),) = seen
    assert record[STATUS] == rr.SUBMITTING
    assert record["agent_run_id"] is None
    assert record["submit_sending"] is True  # marked before the bytes went out
    (named,) = records(mongo_store)
    assert named[STATUS] == rr.SUBMITTED
