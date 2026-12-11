"""No module of ``culture_rules`` imports ``culture_agents``.

culture-rules speaks culture-agents' control API over its Unix socket with a cited client
(``culture_rules/actors/agents_client.py``, cite-don't-import); it never imports the CLI
package. This walks every module's syntax tree and fails on a static ``import`` or absolute
``from ... import`` of it, and on an ``import_module(...)`` or ``__import__(...)`` call whose
first argument is the literal string naming it. A name the code computes (a variable, a
concatenation, an f-string, a keyword argument, ``package=``, an aliased ``import_module``,
``importlib.util.find_spec``) is not seen: the check is a guard against the plain forms, not
proof that no dynamic import exists. A relative ``from .culture_agents import x`` names a
module inside ``culture_rules`` and is not an import of ``culture_agents``.
"""

from __future__ import annotations

import ast
from pathlib import Path

import culture_rules

FORBIDDEN = "culture_agents"
PACKAGE = Path(culture_rules.__file__).resolve().parent
_DYNAMIC = frozenset({"import_module", "__import__"})


def _forbidden(name: object) -> bool:
    return isinstance(name, str) and (name == FORBIDDEN or name.startswith(FORBIDDEN + "."))


def _called_name(func: ast.expr) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def offending_imports(source: str, filename: str = "<source>") -> list[str]:
    """Each line of ``source`` that imports ``culture_agents``, as ``line: what``."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source, filename=filename)):
        if isinstance(node, ast.Import):
            found += [f"{node.lineno}: import {a.name}" for a in node.names if _forbidden(a.name)]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and _forbidden(node.module):
            found.append(f"{node.lineno}: from {node.module} import")
        elif isinstance(node, ast.Call) and _called_name(node.func) in _DYNAMIC and node.args:
            first = node.args[0]
            if isinstance(first, ast.Constant) and _forbidden(first.value):
                found.append(f"{node.lineno}: {_called_name(node.func)}({first.value!r})")
    return found


def test_no_module_under_culture_rules_imports_culture_agents() -> None:
    modules = sorted(PACKAGE.rglob("*.py"))
    assert len(modules) > 50  # the walk found the package
    found = {
        str(path.relative_to(PACKAGE)): hits
        for path in modules
        if (hits := offending_imports(path.read_text(encoding="utf-8"), str(path)))
    }
    assert found == {}


def test_the_check_catches_static_imports_and_literal_dynamic_ones() -> None:
    source = "\n".join(
        [
            "import culture_agents",
            "import os, culture_agents.cli as c",
            "from culture_agents import cli",
            "from culture_agents.cli._client import x",
            "import importlib",
            "importlib.import_module('culture_agents.cli')",
            "from importlib import import_module",
            "import_module('culture_agents')",
            "__import__('culture_agents.cli._client')",
        ]
    )
    # every line but the two that import importlib itself
    assert len(offending_imports(source)) == 7


def test_the_check_leaves_lookalikes_alone() -> None:
    source = "\n".join(
        [
            "import culture_agentsx",
            "from culture_rules.actors import agents_client",
            "import_module('culture_rules.actors')",
            "x = 'culture_agents is spoken over a socket'",
            "from .culture_agents import x",
            "from ..culture_agents.cli import y",
        ]
    )
    assert offending_imports(source) == []


def test_a_name_the_code_computes_is_not_seen() -> None:
    # the documented limit: only literal names are checked
    source = "\n".join(
        [
            "name = 'culture_agents'",
            "import_module(name)",
            "import_module('culture_' + 'agents')",
            "import_module(f'{base}_agents')",
        ]
    )
    assert offending_imports(source) == []
