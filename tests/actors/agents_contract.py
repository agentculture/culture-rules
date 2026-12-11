"""The culture-agents contract, as cited into ``tests/fixtures/culture_agents_contract/``.

Test-only helpers: load a fixture, read the recorded source, and build a validator for a schema
target such as ``control-action.json#/$defs/submit_request``. ``jsonschema`` is a dev dependency
of this repository (never a runtime one); the client under test does not use it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

CONTRACT_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "culture_agents_contract"
SCHEMAS = CONTRACT_DIR / "schemas"
VALID = CONTRACT_DIR / "valid"
SOURCE = CONTRACT_DIR / "SOURCE.json"
ID_BASE = "https://culture.dev/contract/agents/"
RUN_ID = "thor-culture-agents.run.01JDQ5V7M2K8X9Y0Z1A2B3C4D5"


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def source_record() -> dict[str, str]:
    return load_json(SOURCE)


def fixture(schema: str, name: str) -> Any:
    """A valid fixture body: ``fixture("run", "root.running")``."""
    return load_json(VALID / schema / f"{name}.json")


def fixture_paths() -> list[Path]:
    return sorted(VALID.glob("*/*.json"))


def fixture_target(path: Path) -> str:
    """Map ``valid/<stem>/<target>.<label>.json`` to a schema target."""
    target = path.name.split(".", 1)[0]
    if target == "root":
        return f"{path.parent.name}.json"
    return f"{path.parent.name}.json#/$defs/{target}"


def _registry() -> Registry:
    resources = []
    for path in sorted(SCHEMAS.glob("*.json")):
        schema = load_json(path)
        resources.append((schema["$id"], Resource.from_contents(schema)))
    return Registry().with_resources(resources)


_REGISTRY = _registry()


def validator_for(target: str) -> Draft202012Validator:
    """A validator for ``file.json`` or ``file.json#/$defs/name``."""
    return Draft202012Validator({"$ref": ID_BASE + target}, registry=_REGISTRY)


def errors_for(target: str, payload: Any) -> list[str]:
    """The validation errors of ``payload`` against ``target``; empty when it is valid."""
    return [e.message for e in validator_for(target).iter_errors(payload)]
