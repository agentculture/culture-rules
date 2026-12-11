"""What the run-agent actor and the node's hooks send to the core, seen from the core's side.

The fake core logs every request on its Unix socket. Two things are checked from that log:

* the attempt's record is in the store, in ``submitting``, at the moment the submit arrives
  at the core (read by the core's handler itself; no crash hook is injected);
* over whole flows (submit, wait, terminal; submit, then the workflow cancelled; an answer
  lost and replayed) only the version read, the submit, the run reads and the cancel are ever
  sent: never steer, answer, attach, pause, resume or anything else.
"""

from __future__ import annotations

import pytest

from culture_rules.actors import run_records as rr
from culture_rules.engine.runs import BLOCKED_RETRY_S, Containment
from tests.actors.run_agent_rig import COMMIT, HOST, Rig

POST, GET, RUNS = "POST", "GET", "/v1/runs"
STATUS, SUCCEEDED = "status", "succeeded"
ALLOWED = frozenset(
    {
        (GET, "/v1/version"),
        (POST, RUNS),
        (GET, "/v1/runs/{id}"),
        (GET, "/v1/runs/{id}/result"),
        (POST, "/v1/runs/{id}/cancel"),
    }
)
NEVER = ("steer", "answer", "attach", "pause", "resume", "events", "logs", "bundle")


@pytest.fixture
def rig():
    built = Rig()
    try:
        yield built
    finally:
        built.close()


def route(request: dict) -> tuple[str, str]:
    """The request's method and its path with the run id as ``{id}``."""
    parts = request["path"].split("/")
    if len(parts) > 3 and parts[1:3] == ["v1", "runs"]:
        parts[3] = "{id}"
    return request["method"], "/".join(parts)


def routes(rig) -> list[tuple[str, str]]:
    return [route(r) for r in rig.fake.requests]


def assert_only_allowed(rig) -> None:
    sent = routes(rig)
    assert set(sent) <= ALLOWED, sorted(set(sent) - ALLOWED)
    assert not [r for r in rig.fake.requests if any(w in r["path"] for w in NEVER)]


# -- B1: the record before the send ---------------------------------------------------------


def test_the_record_is_in_the_store_when_the_submit_reaches_the_core(rig) -> None:
    seen: list[list[dict]] = []
    book = rig.book

    def handler(method, path, body):
        if method == POST and path == RUNS:
            seen.append(rig.base.find(rr.AGENT_RUN_RECORDS))  # at the moment it arrives
        return book(method, path, body)

    rig.fake.handler = handler
    node = rig.node()
    rig.start(node)
    (at_arrival,) = seen
    (record,) = at_arrival
    (submit,) = rig.fake.seen(POST, RUNS)
    assert record[STATUS] == rr.SUBMITTING
    assert record["agent_run_id"] is None
    assert record["machine"] == HOST
    assert record["socket"] == str(rig.fake.socket_path)
    assert record["deadline"] == submit["body"]["deadline"]  # the repeat can send it again
    assert record["submit_sending"] is True  # marked before the bytes went out
    assert record["submit_may_have_reached"] is False  # no try has ended yet
    assert rig.record()["agent_run_id"] == rig.agent_run()  # and named after the answer


# -- B4: the request log over whole flows ---------------------------------------------------


def test_submit_wait_terminal_sends_only_the_allowed_requests(rig) -> None:
    node = rig.node()
    run_id = rig.start(node)
    for _ in range(2):
        node.run_once()  # reads while the run is active
    rig.book.finish(rig.agent_run(), SUCCEEDED, commits=[COMMIT])
    node.run_once()
    node.run_once()
    assert rig.work(run_id)[STATUS] == SUCCEEDED
    assert_only_allowed(rig)
    sent = set(routes(rig))
    assert {(POST, RUNS), (GET, "/v1/runs/{id}"), (GET, "/v1/runs/{id}/result")} <= sent
    assert (POST, "/v1/runs/{id}/cancel") not in sent


def test_submit_then_workflow_cancel_sends_only_the_allowed_requests(rig) -> None:
    node = rig.node()
    run_id = rig.start(node)
    Containment(rig.base, clock=rig.clock).cancel(run_id, "ops")
    for _ in range(3):
        node.run_once()
    assert rig.record()["terminal_state"] == "cancelled"
    assert_only_allowed(rig)
    assert len(rig.fake.seen(POST, f"{RUNS}/{rig.agent_run()}/cancel")) == 1


def test_a_lost_answer_and_its_replay_send_only_the_allowed_requests(rig) -> None:
    node = rig.node()
    rig.fake.post_stalls = [0.5] * 3
    run_id = rig.start(node)
    rig.advance(BLOCKED_RETRY_S + 1)
    node.run_once()
    rig.book.finish(rig.agent_run(), SUCCEEDED, commits=[COMMIT])
    node.run_once()
    node.run_once()
    assert rig.work(run_id)[STATUS] == SUCCEEDED
    assert_only_allowed(rig)
