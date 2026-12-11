"""Declaration shape for an ``agent`` actor that runs a step as a culture-agents run.

One stored ``agent`` actor is one of three things, chosen by its ``params`` (never guessed):

* the bridge actor: ``params.bridge_url`` is set;
* the run-agent actor (this module): any of the four parameters :data:`RUN_AGENT_PARAMS`
  is present (``agent_id``, ``harness``, ``checkouts``, ``caller``); then every one of them
  is required, ``socket_path`` is optional, and the actor must be pinned to a machine
  (``Actor.machine``);
* otherwise the one-shot ``colleague work`` actor.

A document with ``bridge_url`` and any run-agent parameter is refused. A document with only
some of the four run-agent parameters is refused with the missing one named. A run-agent
actor with no ``machine`` is refused: an actor with no machine runs on any node, and a node
running code from before this actor builds a colleague actor from the same document, so only
a pin keeps it on a node that knows the kind. Standard library only; :func:`run_agent_errors`
returns ``(path, code, message)`` tuples, ``path`` relative to the actor, and never raises.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

__all__ = [
    "BRIDGE_PARAM",
    "RUN_AGENT_PARAMS",
    "is_run_agent",
    "run_agent_errors",
]

BRIDGE_PARAM = "bridge_url"
RUN_AGENT_PARAMS: tuple[str, ...] = ("agent_id", "harness", "checkouts", "caller")
"""The parameters that mark the run-agent kind; all four are required once one is present."""

_MESH_ID = re.compile(r"^[a-z0-9]{1,32}-[a-z0-9_]+(-[a-z0-9_]+)*$")
_HARNESS_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_FORMATS = (("agent_id", _MESH_ID, 96), ("harness", _HARNESS_ID, 64), ("caller", _MESH_ID, 96))
"""The contract's ``mesh_id`` and ``harness_id`` (culture-agents ``contract/common.json``)."""
_PARAMS = "params"
_CHECKOUTS = "checkouts"


def _present(params: Mapping[str, Any], name: str) -> bool:
    value = params.get(name)
    return value is not None and value != "" and value != {}


def is_run_agent(params: Mapping[str, Any]) -> bool:
    """True when ``params`` carry any run-agent parameter (the kind marker)."""
    return any(name in params for name in RUN_AGENT_PARAMS)


def run_agent_errors(params: Any, machine: Any) -> list[tuple[str, str, str]]:
    """The problems of an ``agent`` actor's ``params`` and ``machine`` as ``(path, code,
    message)`` relative to the actor; empty for a bridge or colleague actor."""
    if not isinstance(params, Mapping) or not is_run_agent(params):
        return []
    problems: list[tuple[str, str, str]] = []
    if _present(params, BRIDGE_PARAM):
        problems.append(
            (
                f"{_PARAMS}.{BRIDGE_PARAM}",
                "run_agent_and_bridge",
                "an actor is the bridge actor (bridge_url) or the run-agent actor "
                f"({', '.join(RUN_AGENT_PARAMS)}), never both",
            )
        )
    for name in RUN_AGENT_PARAMS:
        if not _present(params, name):
            problems.append(
                (f"{_PARAMS}.{name}", "required", f"a run-agent actor requires params.{name}")
            )
    for name, pattern, limit in _FORMATS:
        value = params.get(name)
        if _present(params, name) and not (
            isinstance(value, str) and len(value) <= limit and pattern.match(value)
        ):
            problems.append(
                (
                    f"{_PARAMS}.{name}",
                    "run_agent_format",
                    f"params.{name} must be a string in the control API's format "
                    f"({pattern.pattern}, at most {limit} characters)",
                )
            )
    checkouts = params.get(_CHECKOUTS)
    if _present(params, _CHECKOUTS) and not _checkouts_ok(checkouts):
        problems.append(
            (
                f"{_PARAMS}.{_CHECKOUTS}",
                "run_agent_checkouts",
                "params.checkouts must map each clone URL to a checkout path (strings)",
            )
        )
    if not (isinstance(machine, str) and machine):
        problems.append(
            (
                "machine",
                "run_agent_unpinned",
                "a run-agent actor must be pinned to a machine: set machine (an actor with "
                "no machine runs on any node, and an older node builds a colleague actor)",
            )
        )
    return problems


def _checkouts_ok(value: Any) -> bool:
    return isinstance(value, Mapping) and all(
        isinstance(k, str) and k and isinstance(v, str) and v for k, v in value.items()
    )
