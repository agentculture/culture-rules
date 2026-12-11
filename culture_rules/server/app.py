"""The FastAPI application factory. Imported lazily (never at ``culture_rules.server`` import).

``create_app(store, ...)`` closes over configuration only (the store handle, admins, hooks);
no request or session state lives in the process, so any number of instances can serve one
store active-active. Every request resolves to a :class:`~culture_rules.auth.principal.Principal`
in a middleware that runs before routing (401 if it cannot, 403 if the route's required role
from :func:`culture_rules.auth.policy.required_role` is not held), so no handler ever runs for
an unauthenticated or unauthorized caller. Every mutating route goes through an audited verb.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, Query, Request, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import APIKeyHeader, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from culture_rules.actors import agent, human
from culture_rules.actors.code import InlineScriptDenied
from culture_rules.actors.secrets import SecretError
from culture_rules.auth import guards
from culture_rules.auth.policy import CoreRoutes, required_role
from culture_rules.auth.principal import AuthError, Forbidden, Principal
from culture_rules.auth.resolve import ACCESS_HEADER, DEV_IDENTITY_HEADER, AuthSettings, Resolver
from culture_rules.auth.tokens import SERVICE_TOKENS, ServiceTokens, TokenError
from culture_rules.engine import replay as replay_engine
from culture_rules.engine.audit import AuditError, AuditLog
from culture_rules.engine.decisions import RULE_DECISIONS, decisions_for
from culture_rules.engine.lifecycle import Lifecycle, LifecycleError, PermissionDenied
from culture_rules.engine.runs import (
    RUN_COLLECTIONS,
    RUNS_COLLECTION,
    Containment,
    Executor,
    RunError,
    active_runs,
    drained_machines,
    is_paused,
)
from culture_rules.events.ingest import QUARANTINE_COLLECTION, ensure_quarantine_ttl
from culture_rules.extensions import ApiContext, WebhookRouteEntry, registry
from culture_rules.model import describe
from culture_rules.model.action_kinds import describe_kinds
from culture_rules.model.builtin_steps import describe_builtins
from culture_rules.model.paragraph import workflow_paragraph
from culture_rules.ops.health import health_status
from culture_rules.ops.nodename import node_name
from culture_rules.server import actor_guards, events, humans, static
from culture_rules.server import status as read_models
from culture_rules.server.caching import NO_STORE, NoStoreByDefault
from culture_rules.server.model_actors import register_model_actors as _register_model_actors
from culture_rules.server.repos import RepoTarget, repos_from_env
from culture_rules.server.rollouts import ROLLOUTS_COLLECTION, Rollouts
from culture_rules.server.run_view import with_agent_runs
from culture_rules.server.service import (
    DEFINITION_KINDS,
    Conflict,
    Definitions,
    Invalid,
    Keysets,
    NotFound,
    RevisionConflict,
    RuleReferenced,
    ServiceError,
    Variables,
)
from culture_rules.store.migrations import backfill_run_ids, disable_typeless_event_rules
from culture_rules.store.port import VARIABLE_GUARDS_COLLECTION, StoragePort

__all__ = [
    "API_VERSION",
    "BRIDGE_CALLBACK_RE",
    "HOOK_PATHS",
    "IDENTITY_HEADER",
    "create_app",
    "current_identity",
    "current_principal",
]

# The only requests that skip principal resolution: ``POST`` to exactly the registered webhook
# paths (the receivers, authenticated by their own signature/token check). Exact string match
# on the decoded *and* raw path, so a prefix, a trailing slash, a case or percent-encoding
# variant, or the ``/api`` alias never matches. Nothing else is public - not even ``/health``.
# ``create_app`` exempts the routes it mounts from the extension registry; HOOK_PATHS is the
# built-in apps' set (``/hooks/github``, ``/hooks/jira``).
HOOK_PATHS = frozenset(route.path for route in registry().webhook_routes())
BRIDGE_CALLBACK_RE = agent.BRIDGE_CALLBACK_RE
"""The one other exemption: ``POST`` to a bridge callback path,
``/bridge-invocations/bri_<24 hex>/events`` (full match, same raw-path and ``/api`` rules).
The bridge holds only the per-attempt callback token, which the handler checks against the
stored hash; the token is no credential anywhere else."""

API_VERSION = "1.0.0"
"""The HTTP contract version (independent of the package version, so a release bump never
churns ``api/openapi.json``); bump it when the contract changes incompatibly."""
IDENTITY_HEADER = DEV_IDENTITY_HEADER
"""Dev-only identity header; honoured only with ``AuthSettings(insecure_dev_identity=True)``."""
_ALL_COLLECTIONS = tuple(
    dict.fromkeys(
        (
            *DEFINITION_KINDS,
            "secrets",
            SERVICE_TOKENS,
            *RUN_COLLECTIONS,
            RULE_DECISIONS,
            QUARANTINE_COLLECTION,
            ROLLOUTS_COLLECTION,
            VARIABLE_GUARDS_COLLECTION,  # written in delete and rule-write transactions
        )
        + events.STREAMABLE
    )
)

AnswerAsk = Callable[[StoragePort, str, Any, str], Any]


# --------------------------------------------------------------------------- schemas


class ErrorItem(BaseModel):
    path: str = ""
    code: str
    message: str
    current_revision: int | None = Field(
        default=None,
        description="revision_conflict only: the workflow's stored revision, to reload at",
    )


class ErrorBody(BaseModel):
    code: str
    message: str
    errors: list[ErrorItem] = Field(default_factory=list)


class ErrorEnvelope(BaseModel):
    error: ErrorBody


class Health(BaseModel):
    """ops.health.health_status: status is ok, degraded or down; details vary by node."""

    model_config = ConfigDict(extra="allow")
    status: str
    version: str = Field(description="the culture-rules package version serving this API")


class ItemList(BaseModel):
    items: list[dict[str, Any]]


class RunPage(ItemList):
    next_cursor: str | None = Field(
        default=None, description="with since: the next page's cursor; null on the last page"
    )


class Controls(BaseModel):
    paused: bool
    drained: list[str]


class RunStart(BaseModel):
    rule_id: str
    trigger: dict[str, Any] = Field(default_factory=dict)
    upstream: dict[str, dict[str, Any]] | None = None


class WorkflowRun(BaseModel):
    inputs: dict[str, Any] = Field(default_factory=dict)


class RunCancel(BaseModel):
    reason: str = ""


class StopRunsRequest(BaseModel):
    apply: bool = Field(False, description="false = dry-run: list the active runs, cancel nothing")
    reason: str = Field(
        "", description="recorded on each cancelled run; default 'rule disabled: stopped by <you>'"
    )


class DescribeEntry(BaseModel):
    label: str = Field(description="When/If/and/Then/... for a rule; 1, 3.1 ... for a step")
    text: str
    depth: int = Field(description="nesting: a loop's body is one deeper")
    step: str | None = Field(default=None, description="the step id (workflow entries only)")


class ParagraphSegment(BaseModel):
    """One piece of a workflow's paragraph (model/paragraph.py)."""

    model_config = ConfigDict(extra="allow")

    part: str = Field(description="start, step or then")
    text: str


class Paragraph(BaseModel):
    """A workflow's rules and steps as one paragraph of fixed phrases (#69, no AI)."""

    segments: list[ParagraphSegment]
    text: str = Field(description="the segments joined")


class Description(BaseModel):
    """d19: a plain description generated only from the definition's config (no AI)."""

    id: str
    kind: str = Field(description="rule or workflow")
    description: str | None = Field(
        default=None, description="workflow only: its own plain description, empty when none"
    )
    paragraph: Paragraph | None = Field(
        default=None, description="workflow only: its rules and steps as one paragraph"
    )
    lines: list[str] = Field(description="the entries as text, one per line")
    entries: list[DescribeEntry]


class ActiveRun(BaseModel):
    id: str
    status: str | None = None
    started_at: str | None = None


class StopRunsResult(BaseModel):
    """d17: the active runs of a disabled rule, and which of them this call cancelled."""

    rule_id: str
    applied: bool
    runs: list[ActiveRun] = Field(description="the active runs, oldest first (at most 50)")
    total: int = Field(description="how many runs were active")
    cancelled: list[str] = Field(
        description="ids this call cancelled (status cancelled); empty in a dry-run"
    )


class ImportRequest(BaseModel):
    files: dict[str, str] | None = Field(
        None, description="relative path (rules/<id>.json, ...) -> text; or give `repo`"
    )
    repo: str | None = Field(
        None, description="read from this configured repository (GET /repos) instead of files"
    )
    directory: str = Field("", description="with `repo`: the definitions directory inside it")
    ref: str | None = Field(None, description="with `repo`: branch or tag to read")
    apply: bool = Field(False, description="false = dry-run plan only")


class ImportChange(BaseModel):
    kind: str
    id: str
    path: str
    action: str


class ImportPlan(BaseModel):
    applied: bool
    changes: list[ImportChange]
    errors: list[ErrorItem] = Field(default_factory=list)


class ExportResult(BaseModel):
    format: str
    files: dict[str, str]


class RepoExportRequest(BaseModel):
    repo: str = Field(description="a configured repository name (GET /repos)")
    format: str = Field("json", description="json | yaml")
    directory: str = Field("", description="the definitions directory inside the repository")
    apply: bool = Field(False, description="false = dry-run plan only; true = write + commit")
    push: bool = Field(False, description="with apply: git push origin HEAD after committing")


class RepoExportResult(BaseModel):
    repo: str
    applied: bool
    committed: bool
    pushed: bool
    commit: str | None = None
    changes: list[ImportChange]


class Repo(BaseModel):
    name: str = Field(description="what clients pass as `repo`")
    url: str = Field(description="the configured location: a local path or a git remote")
    writable: bool = Field(description="a local working tree: exports can commit to it")


class RepoList(BaseModel):
    items: list[Repo]


class Ask(BaseModel):
    """A human ask (``asks`` collection, culture_rules/actors/human.py)."""

    model_config = ConfigDict(extra="allow")
    id: str
    run_id: str | None = None
    step_id: str | None = None
    question: str | None = None
    options: list[Any] | None = None
    deadline: str | None = None
    status: str = Field(description="open | answered | expired")
    asked_at: str | None = None


class AskList(BaseModel):
    items: list[Ask]


class MachineLoad(BaseModel):
    cpu: float | None = Field(description="percent 0-100; null = not reported")
    gpu: float | None
    mem: float | None


class RunningStep(BaseModel):
    step: str
    workflow: str
    run_id: str


class MachineStatus(BaseModel):
    name: str
    online: bool = Field(description="latest heartbeat younger than 30 s")
    last_seen: str | None = Field(description="latest heartbeat, ISO-8601; null = never")
    load: MachineLoad | None = Field(description="null while offline or never reported")
    running: list[RunningStep]
    queue_depth: int = Field(description="pending steps of active runs bound to this machine")
    engine_version: str | None = Field(
        description="engine version from the latest heartbeat; null = unknown or never beat"
    )


class MachineStatusList(BaseModel):
    items: list[MachineStatus]


class RolloutStep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    applied_at: str = Field(description="ISO-8601 timestamp with a UTC offset")
    outcome: str | dict[str, Any] = Field(
        description="a short string, or a small object of scalars / flat lists of scalars"
    )


class RolloutWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(description="the release version; must equal the rollout id")
    snapshot: list[str] = Field(description="ids of the rules enabled when the rollout paused")
    steps: dict[str, RolloutStep] = Field(
        description="step name ([a-z0-9:_.-]+, e.g. pause, upgrade:<host>) -> what happened"
    )


class Rollout(RolloutWrite):
    model_config = ConfigDict(extra="allow")
    id: str
    updated_by: str
    updated_at: str | None = None
    snapshot_at: str | None = Field(
        default=None,
        description="when the snapshot was recorded (server time); null = not recorded",
    )


class RolloutStepWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: str | dict[str, Any] = Field(
        description="a short string, or a small object of scalars / flat lists of scalars"
    )


class RolloutSnapshotWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot: list[str] = Field(description="ids of the rules enabled when the rollout paused")


class RolloutList(BaseModel):
    items: list[Rollout]


class AskAnswer(BaseModel):
    answer: Any


class WhoAmI(BaseModel):
    identity: str
    kind: str = Field(description="sso | service | agent")
    roles: list[str] = Field(description="viewer < editor < admin")


class ReplayRequest(BaseModel):
    rule_id: str | None = Field(None, description="report only this rule (matching sees all)")
    limit: int | None = Field(None, ge=1, le=10000, description="replay at most N events")


class PurgeRequest(BaseModel):
    apply: bool = Field(False, description="false = dry-run: check only, remove nothing")


class VariableWrite(BaseModel):
    value: Any = Field(description="a JSON scalar, or a flat list of JSON scalars")
    description: str | None = Field(None, description="what the variable is for")


class VariableItem(BaseModel):
    item: Any = Field(description="a JSON scalar of the list's item type")


class VariableReferrer(BaseModel):
    id: str
    name: str | None = None
    enabled: bool
    deleted: bool = Field(description="true = the rule is soft-deleted")


class VariableDeleteResult(BaseModel):
    name: str
    dry_run: bool
    version: int = Field(description="the live version the delete retires")
    deleted_version: int = Field(
        description="the tombstone version: written when applied, planned on a dry run"
    )
    not_blocking: list[VariableReferrer] = Field(
        description="rules that reference the variable but are disabled or soft-deleted, so "
        "do not block the delete; once it is deleted, enabling or restoring one is refused "
        "(variable_undefined) until the variable is set again"
    )


class ActionChoice(BaseModel):
    value: str
    label: str


class ActionParam(BaseModel):
    name: str
    type: str = Field(description="str | int | bool | dict | list | any")
    required: bool = Field(description="must be non-empty")
    label: str = Field(description="how a picker names it; empty: the name")
    widget: str = Field(
        description="multiline | json | number | buttons | command | command_args | "
        "discord_guild | discord_channel | hidden; empty: by type"
    )
    choices: list[ActionChoice] = Field(description="a closed set of values, or empty")
    options_from: str = Field(
        description="the chosen actor's params key that lists (or, as a mapping, names) the values"
    )
    choose: str = Field(description="the prompt of the empty choice")
    args_for: str = Field(
        description="on a command_args param: the sibling command param it holds arguments for"
    )
    needs_actor_param: str = Field(description="shown only when the chosen actor has it set")
    advanced: bool = Field(description="rarely set: an editor keeps it behind a fold")
    needed: bool = Field(
        description="not required of a stored step (the port refuses it at run time) "
        "but an editor asks for it"
    )


class ActionShownAs(BaseModel):
    when_param: str
    kind: str


class ActionKindItem(BaseModel):
    kind: str
    label: str = Field(description="a short name for pickers (the summary when none)")
    summary: str
    lenient: bool = Field(description="required params are not enforced (legacy-tolerant)")
    aliases: list[str] = Field(description="legacy names of the kind")
    params: list[ActionParam] = Field(description="in the order a picker shows them")
    any_of: list[list[str]] = Field(description="groups of which at least one param must be set")
    actors: list[dict[str, Any]] = Field(
        description="alternative clauses (OR) over an enabled actor, each an AND of: kinds, "
        "not_kinds, surface, declares_action, has, has_any"
    )
    actorless: bool = Field(description="offered even when no enabled actor can perform it")
    declarable_by_apps: bool = Field(
        description="an app actor may list it in params.actions (the Actors tab offers it)"
    )
    shown_as: ActionShownAs | None = Field(
        description="a stored action of this kind that sets when_param is shown, and saved, as "
        "kind (a legacy form another kind took over); null for most kinds"
    )


class ActionKindList(BaseModel):
    items: list[ActionKindItem] = Field(description="the registered kinds, in catalogue order")


class BuiltinPort(BaseModel):
    name: str
    type: str = Field(
        description="a workflow port type: string | number | integer | boolean | "
        "object | array | any"
    )
    required: bool


class BuiltinItem(BaseModel):
    name: str = Field(description="what a code step's config.builtin names")
    label: str = Field(description="how a picker names it (its describe phrase when none)")
    inputs: list[BuiltinPort] = Field(
        description="the typed ports it takes, in order; empty: none declared"
    )
    outputs: list[BuiltinPort] = Field(
        description="the typed ports it gives, in order; empty: none declared"
    )


class BuiltinList(BaseModel):
    items: list[BuiltinItem] = Field(description="the registered builtins, in registration order")


class KeysetSummary(BaseModel):
    set: str = Field(description="the set's name")
    keys: int = Field(description="how many live keys it holds")


class KeysetList(BaseModel):
    items: list[KeysetSummary]


class KeysetKey(BaseModel):
    key: str
    first_seen: str = Field(description="ISO-8601, when the key was first added")
    expires_at: str = Field(description="ISO-8601, when its window passes")


class KeysetShow(BaseModel):
    set: str
    items: list[KeysetKey] = Field(description="the live keys, by key")


class KeysetClearRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str | None = Field(None, description="forget only this key; absent = the whole set")
    dry_run: bool = Field(True, description="true = report what would go, delete nothing")


class KeysetClearResult(BaseModel):
    set: str
    key: str | None
    dry_run: bool
    count: int = Field(
        description="dry run: live keys that would go (1 or 0 for a key); applied: deleted"
    )


class MigrateRequest(BaseModel):
    apply: bool = Field(False, description="false = dry-run: list only, change nothing")


class TypelessRule(BaseModel):
    id: str
    name: str | None = None
    enabled_before: bool = Field(description="false: already disabled, left as is")


class TypelessMigration(BaseModel):
    rules: list[TypelessRule]
    applied: bool


class NotesChange(BaseModel):
    id: str
    name: str | None = None
    nodes: list[str] = Field(description="'workflow' and/or the ids of the steps changed")


class NotesMigration(BaseModel):
    workflows: list[NotesChange]
    applied: bool


class OrphanAdoption(BaseModel):
    rule_id: str
    rule_name: str | None = None
    workflow_id: str = Field(description="the stepless workflow it gets (or would get)")


class NotAdopted(BaseModel):
    rule_id: str
    rule_name: str | None = None
    workflow_id: str = Field(description="the workflow the rule points at")
    reason: str = Field(description="'missing' or 'deleted'; never written")


class OrphanMigration(BaseModel):
    rules: list[OrphanAdoption]
    not_adopted: list[NotAdopted]
    applied: bool


class BackfillResult(BaseModel):
    count: int = Field(description="run documents updated (or that would be, in a dry-run)")
    applied: bool


class PurgeResult(BaseModel):
    collection: str
    id: str
    applied: bool


class TokenIssue(BaseModel):
    name: str = Field(description="the identity the token authenticates as")
    roles: list[str]
    kind: str = Field("service", description="service | agent")


class TokenRecord(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    identity: str
    kind: str
    roles: list[str]
    revoked_at: str | None = None


class IssuedTokenBody(TokenRecord):
    token: str = Field(description="the bearer secret; shown once, stored only as a hash")


class TokenList(BaseModel):
    items: list[TokenRecord]


ERRORS: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorEnvelope, "description": "Not found"},
    409: {"model": ErrorEnvelope, "description": "Wrong state / already exists"},
    422: {"model": ErrorEnvelope, "description": "Validation failed (errors listed)"},
}


# --------------------------------------------------------------------------- identity

_BEARER = HTTPBearer(auto_error=False, description="Service token: Bearer crt_<id>.<secret>")
_ACCESS = APIKeyHeader(
    name=ACCESS_HEADER,
    auto_error=False,
    description="Cloudflare Access JWT (honoured on the loopback listener only)",
)


def current_principal(request: Request) -> Principal:
    """The principal the auth middleware resolved for this request (never re-parsed here)."""
    return request.state.principal


def current_identity(principal: Annotated[Principal, Depends(current_principal)]) -> str:
    """The audit identity of the caller."""
    return principal.identity


Identity = Annotated[str, Depends(current_identity)]
Caller = Annotated[Principal, Depends(current_principal)]


def _ask_status(code: str) -> int:
    if code == "ask_not_found":
        return 404
    if code in ("invalid_answer", "unsupported_schema_version"):
        return 422
    return 409  # ask_already_answered, ask_expired


# --------------------------------------------------------------------------- app


def _envelope(status: int, code: str, message: str, errors: Any = ()) -> JSONResponse:
    items = [
        {
            "path": str(e.get("path", "")),
            "code": str(e.get("code", code)),
            "message": str(e.get("message", "")),
            **({"current_revision": e["current_revision"]} if "current_revision" in e else {}),
        }
        for e in errors
    ]
    body = {"error": {"code": code, "message": message, "errors": items}}
    return JSONResponse(status_code=status, content=body)


def _run_status(code: str) -> int:
    if code.endswith("_not_found"):
        return 404
    if code.startswith(("invalid", "workflow_", "trigger")):
        return 422 if code.startswith("invalid") else 409
    return 409


def _install_errors(app: FastAPI) -> None:
    status = {
        Invalid: 422,
        NotFound: 404,
        Conflict: 409,
        RuleReferenced: 409,
        RevisionConflict: 409,
    }

    @app.exception_handler(ServiceError)
    async def _service(request: Request, exc: ServiceError) -> JSONResponse:
        return _envelope(status.get(type(exc), 400), exc.code, exc.message, exc.errors)

    @app.exception_handler(PermissionDenied)
    async def _denied(request: Request, exc: PermissionDenied) -> JSONResponse:
        return _envelope(403, "forbidden", str(exc))

    @app.exception_handler(LifecycleError)
    async def _lifecycle(request: Request, exc: LifecycleError) -> JSONResponse:
        return _envelope(409, "conflict", str(exc))

    @app.exception_handler(AuditError)
    async def _audit(request: Request, exc: AuditError) -> JSONResponse:
        return _envelope(400, "bad_identity", str(exc))

    @app.exception_handler(RunError)
    async def _run(request: Request, exc: RunError) -> JSONResponse:
        return _envelope(_run_status(exc.code), exc.code, exc.message, exc.details)

    @app.exception_handler(human.AskError)
    async def _ask(request: Request, exc: human.AskError) -> JSONResponse:
        return _envelope(_ask_status(exc.code), exc.code, exc.message)

    @app.exception_handler(InlineScriptDenied)
    async def _inline(request: Request, exc: InlineScriptDenied) -> JSONResponse:
        return _envelope(403, exc.code, str(exc))

    @app.exception_handler(SecretError)
    async def _secret(request: Request, exc: SecretError) -> JSONResponse:
        return _envelope(422, "secret_literal", str(exc))

    @app.exception_handler(TokenError)
    async def _token(request: Request, exc: TokenError) -> JSONResponse:
        code = {"not_found": 404, "conflict": 409}.get(exc.code, 422)
        return _envelope(code, exc.code, exc.message)

    @app.exception_handler(NotImplementedError)
    async def _todo(request: Request, exc: NotImplementedError) -> JSONResponse:
        return _envelope(501, "not_implemented", str(exc))

    @app.exception_handler(RequestValidationError)
    async def _request(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"path": ".".join(str(p) for p in e["loc"]), "code": e["type"], "message": e["msg"]}
            for e in exc.errors()
        ]
        return _envelope(422, "invalid", "request validation failed", errors)


def _run_summary(doc: dict[str, Any]) -> dict[str, Any]:
    wf = doc.get("workflow") or {}
    return {
        "hosts": read_models.run_hosts(doc),
        "id": doc["id"],
        "status": doc.get("status"),
        "rule_id": (doc.get("rule") or {}).get("id"),
        "workflow_id": wf.get("id"),
        "started_by": doc.get("started_by"),
        "created_at": doc.get("created_at"),
        "finished_at": doc.get("finished_at"),
    }


def _hosts(doc: dict[str, Any]) -> list[str]:
    return read_models.run_hosts(doc)


def _filter_runs_by_host(docs: list[dict[str, Any]], host: str | None) -> list[dict[str, Any]]:
    """Narrow run documents to a dispatch host (rule and workflow filter in the store)."""
    return [d for d in docs if host in _hosts(d)] if host else docs


_EARLIEST = datetime(1, 1, 1, tzinfo=UTC)


def _moment(value: Any) -> datetime | None:
    """An ISO-8601 timestamp as an aware datetime (naive = UTC), or None."""
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _finished_key(doc: Mapping[str, Any]) -> tuple[datetime, str]:
    """A run's place in the ``since`` order: when it finished (else last updated); a run
    without a readable time sorts first, so a ``since`` filter keeps it (fail closed)."""
    moment = _moment(doc.get("finished_at") or doc.get("updated_at"))
    return (moment or _EARLIEST, str(doc.get("id")))


def _page_bound(since: str | None, cursor: str | None) -> tuple[datetime, str] | None:
    """The exclusive lower bound of a ``since`` page: the cursor's, else ``(since, "")``."""
    if cursor:
        at, _, rid = cursor.partition("|")
        moment = _moment(at) if rid else None
        if moment is None:
            raise Invalid("invalid cursor", [{"path": "cursor", "code": "invalid_cursor"}])
        return moment, rid
    start = _moment(since) if since else _EARLIEST
    if start is None:
        message = "since must be an ISO-8601 timestamp"
        raise Invalid(message, [{"path": "since", "code": "invalid_timestamp", "message": message}])
    return start, ""


def _runs_listing(
    docs: list[dict[str, Any]], limit: int, since: str | None, cursor: str | None
) -> dict[str, Any]:
    """``GET /runs``'s answer: newest created first, or (with ``since``/``cursor``) a page."""
    if since is None and cursor is None:
        newest = sorted(docs, key=lambda d: d.get("created_at") or "", reverse=True)
        return {"items": [_run_summary(d) for d in newest[: max(limit, 0)]], "next_cursor": None}
    page, next_cursor = _runs_since_page(docs, since, cursor, limit)
    return {"items": [_run_summary(d) for d in page], "next_cursor": next_cursor}


def _runs_since_page(
    docs: list[dict[str, Any]], since: str | None, cursor: str | None, limit: int
) -> tuple[list[dict[str, Any]], str | None]:
    """Runs finished at or after ``since`` (or after ``cursor``), oldest finish first, one
    page of ``limit``; the cursor of the next page, or None when this page is the last."""
    bound = _page_bound(since, cursor)
    if cursor:
        keyed = [(k, d) for d in docs if (k := _finished_key(d)) > bound]
    else:
        keyed = [(k, d) for d in docs if (k := _finished_key(d)) >= bound or k[0] == _EARLIEST]
    keyed.sort(key=lambda pair: pair[0])
    page = keyed[: max(limit, 1)]
    if len(keyed) <= len(page):
        return [d for _, d in page], None
    last = page[-1][0]
    return [d for _, d in page], f"{last[0].isoformat()}|{last[1]}"


def create_app(
    store: StoragePort,
    *,
    admins: tuple[str, ...] = (),
    host: str | None = None,
    answer_ask: AnswerAsk | None = None,
    auth: AuthSettings | None = None,
    web_dist: Path | None = None,
    repos: Sequence[RepoTarget] | None = None,
    resolve_secret: Callable[[str], str] | None = None,
    discord_transport: Any = None,
    models_transport: Any = None,
) -> FastAPI:
    """Build the API over ``store``. Holds configuration only, never request state.

    ``auth`` configures the listener this app serves (default: the LAN listener, service
    tokens only, no dev header); ``admins`` are identities elevated to the admin role.
    ``web_dist`` is the built web UI to serve at ``/`` (default: the packaged ``web_dist``;
    nothing is mounted when it does not exist). ``repos`` are the definition repositories
    clients may name (default: ``CULTURE_RULES_REPOS``, see :mod:`culture_rules.server.repos`).
    ``resolve_secret`` and ``discord_transport`` replace the grant resolver and the Discord
    HTTP transport behind ``GET /actors/{id}/discord/targets`` (tests); ``models_transport``
    replaces the gateways' ``/v1/models`` transport behind ``POST /actors/enrol-models``,
    which resolves its key grant through ``resolve_secret`` too (tests).
    """
    ensure = getattr(store, "ensure_collections", None)
    if callable(ensure):
        ensure(*_ALL_COLLECTIONS)
    ensure_quarantine_ttl(store)  # its webhooks quarantine reserved event types
    audit = AuditLog(host=host)
    defs = Definitions(store, audit)
    life = Lifecycle(store, audit, admins=admins)
    tokens = ServiceTokens(store, audit)
    resolver = Resolver((auth or AuthSettings()).with_admins(admins), tokens)
    containment = Containment(store, audit)
    node = host or node_name()
    targets = {r.name: r for r in (repos_from_env() if repos is None else repos)}

    executor = Executor(store, node, {}, audit=audit)
    if answer_ask is None:

        def answer_ask(store_: StoragePort, ask_id: str, answer: Any, identity: str) -> Any:
            return human.answer_ask(store_, executor, ask_id, answer, identity, audit=audit)

    app = FastAPI(
        title="culture-rules API",
        version=API_VERSION,
        description=(
            "HTTP API of the culture-rules editor. Definition bodies follow the JSON Schemas "
            "in schemas/ (rule, workflow, actor, machine). Stateless: any instance serves any "
            "request from the shared store."
        ),
        dependencies=[Security(_BEARER), Security(_ACCESS)],
        responses={
            401: {"model": ErrorEnvelope, "description": "No valid credential"},
            403: {"model": ErrorEnvelope, "description": "Role not held"},
        },
    )
    _install_errors(app)
    routes = registry().webhook_routes()
    hook_paths = frozenset(route.path for route in routes)
    _install_auth(app, resolver, humans.HumanSignIn(store, audit), hook_paths)
    # Registration order is route-matching and schema order: /machines/status (ops) must
    # come before the definition routes so /machines/{id} cannot shadow it.
    _register_auth_routes(app, tokens)
    _register_ops(app, store, node)
    _register_migrations(app, store, defs)
    _register_variables(app, Variables(store, audit))
    _register_actions(app)
    _register_steps(app)
    _register_keysets(app, Keysets(store, audit=audit))
    _register_rollouts(app, Rollouts(store, audit))
    for kind in DEFINITION_KINDS:
        _register_kind(app, kind, defs, life, store, audit)
    _register_runs(app, store, defs, executor, containment)
    _register_controls(app, store, containment)
    _register_exchange(app, store, defs, targets)
    _register_asks(app, store, answer_ask)
    _register_stream(app, store)
    added = len(app.router.routes)
    _register_hooks(app, store, routes)
    extension_routes = app.router.routes[added:]
    _register_bridge_callbacks(app, store)
    added = len(app.router.routes)
    _register_api_routes(
        app, ApiContext(store, resolve_secret, {"discord_transport": discord_transport})
    )
    extension_routes += app.router.routes[added:]
    _register_model_actors(app, store, defs, resolve_secret, models_transport)
    # every route mounted so far that no extension mounted: a declared extension role never
    # applies to a request one of them matches (auth.policy). The SPA fallback below is not
    # an API route (it serves browser GETs only) and is left out.
    # configuration fixed at build (like the routes), not request state: kept off app.state
    app.core_routes = core_routes_of(app.router.routes, extension_routes)
    static.install(app, web_dist)
    # outermost: every answer, 401/403 envelopes included, says how it may be cached
    app.add_middleware(NoStoreByDefault)
    return app


def core_routes_of(routes: Sequence[Any], extension_routes: Sequence[Any] = ()) -> CoreRoutes:
    """The method-bearing ``routes`` not in ``extension_routes``, as :class:`CoreRoutes`."""
    skip = {id(route) for route in extension_routes}
    return CoreRoutes(
        (route.methods, route.path_regex)
        for route in routes
        if id(route) not in skip
        and getattr(route, "methods", None)
        and hasattr(route, "path_regex")
    )


def _install_auth(
    app: FastAPI,
    resolver: Resolver,
    sign_in: humans.HumanSignIn,
    hook_paths: frozenset[str] = HOOK_PATHS,
) -> None:
    from starlette.concurrency import run_in_threadpool  # noqa: PLC0415

    @app.middleware("http")
    async def authenticate(request: Request, call_next):
        """Resolve the principal and check the route's role before routing (any handler)."""
        if _hook_exempt(request, hook_paths):
            request.state.principal = None  # the hook handler authenticates the delivery
            return await call_next(request)
        try:
            principal = resolver.resolve(request.headers)
            core = getattr(app, "core_routes", None)
            need = required_role(request.method, request.url.path, core)
            if not principal.has_role(need):
                raise Forbidden("forbidden_role", f"{need} role required")
        except AuthError as exc:
            return _envelope(exc.status, exc.code, exc.message)
        request.state.principal = principal
        if sign_in.needed(principal):  # a person's first request in this process
            # the store is sync: off the event loop. HumanSignIn never raises.
            await run_in_threadpool(sign_in, principal)
        return await call_next(request)


def _hook_exempt(request: Request, hook_paths: frozenset[str] = HOOK_PATHS) -> bool:
    """``POST`` to an exact ``hook_paths`` entry (the mounted webhook routes) or a
    :data:`BRIDGE_CALLBACK_RE` path, as sent (not via ``/api``, not encoded)."""
    if request.method != "POST":
        return False
    scope = request.scope
    path = scope.get("path", "")
    if scope.get(static._FLAG):  # /api alias
        return False
    if path not in hook_paths and BRIDGE_CALLBACK_RE.fullmatch(path) is None:
        return False
    raw = scope.get("raw_path")
    return raw is None or raw == path.encode("ascii")


def _register_hooks(
    app: FastAPI, store: StoragePort, routes: Sequence[WebhookRouteEntry] | None = None
) -> None:
    """The registered webhook routes (``POST /hooks/github`` and ``POST /hooks/jira`` from
    the built-in apps): public, signature-authenticated, mounted in registration order.

    Kept out of the OpenAPI contract (``include_in_schema=False``): they are called by
    GitHub/Jira, not by the CLI, MCP or web clients the contract types, and the contract's
    global 401/403 envelope and credential schemes do not apply to them.
    """
    for route in registry().webhook_routes() if routes is None else routes:
        app.include_router(route.factory(store), include_in_schema=False)


class BridgeEventAck(BaseModel):
    """What :func:`culture_rules.actors.agent.record_bridge_event` did with the event."""

    status: str = Field(
        description="recorded | duplicate | invalid | unauthorized | unknown | expired"
    )


_BRIDGE_EVENT_SCHEMA = {
    "type": "object",
    "required": ["kind", "sequence"],
    "properties": {
        "event_id": {"type": "string"},
        "sequence": {"type": "integer"},
        "kind": {
            "type": "string",
            "enum": [*agent.TERMINAL_KINDS, *agent.NON_TERMINAL_KINDS],
        },
        "payload": {"type": "object"},
    },
}


_BRIDGE_CALLBACK_ROUTE = "/bridge-invocations/{invocation_id}/events"


async def _capped_body(request: Request, limit: int) -> bytes | None:
    """The request body, or None once it is (declared or streamed) over ``limit`` bytes."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        return None
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _bearer_of(header: str) -> str:
    """The token of an ``Authorization: Bearer`` header, else ``""``."""
    return header[len("Bearer ") :] if header.startswith("Bearer ") else ""


def _json_or_none(body: bytes) -> Any:
    """The UTF-8 JSON body, or None when it is not."""
    try:
        return json.loads(body.decode("utf-8"))
    except ValueError:  # UnicodeDecodeError and JSONDecodeError are ValueErrors
        return None


def _register_bridge_callbacks(app: FastAPI, store: StoragePort) -> None:
    """``POST /bridge-invocations/{id}/events``: a bridge's callback, recorded in the store.

    Exempt from principal resolution (:func:`_hook_exempt`); authenticated by the per-attempt
    callback token in ``Authorization: Bearer``. The node delivers recorded results on its
    next cycle (:func:`culture_rules.actors.agent.redeliver_bridge`).
    """
    from starlette.concurrency import run_in_threadpool  # noqa: PLC0415

    ack = {"model": BridgeEventAck}

    @app.post(
        _BRIDGE_CALLBACK_ROUTE,
        tags=["bridge"],
        operation_id="bridge_callback",
        response_model=BridgeEventAck,
        summary="Bridge callback event (callback token auth)",
        description=(
            "Called by a cultureagent bridge, not by clients: one callback event "
            "(heartbeat, progress, completed, failed, ...) for a bridge invocation. "
            "Authenticated only by that invocation's callback token (Bearer); no service "
            "token or Access JWT applies. The node delivers a recorded result to its run."
        ),
        responses={
            200: {**ack, "description": "Recorded, or a duplicate of one already recorded"},
            400: {**ack, "description": "Not a callback event"},
            401: {**ack, "description": "Missing or wrong callback token"},
            404: {**ack, "description": "No such bridge invocation"},
            410: {**ack, "description": "The attempt was expired or superseded"},
            413: {**ack, "description": "Event too large"},
        },
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {"application/json": {"schema": _BRIDGE_EVENT_SCHEMA}},
            },
        },
    )
    async def bridge_callback(invocation_id: str, request: Request) -> JSONResponse:
        body = await _capped_body(request, agent.BRIDGE_MAX_EVENT_BYTES)
        if body is None:
            return JSONResponse({"status": "too_large"}, status_code=413)
        header = request.headers.get("authorization", "")
        token = _bearer_of(header)
        event = _json_or_none(body)
        outcome = await run_in_threadpool(
            agent.record_bridge_event, store, invocation_id, token, event
        )
        return JSONResponse({"status": outcome}, status_code=agent.BRIDGE_EVENT_STATUS[outcome])

    generate = app.openapi

    def openapi() -> dict[str, Any]:
        """The app's schema, minus the global credential schemes and 403 on this route."""
        if app.openapi_schema is None:
            schema = generate()
            op = schema["paths"][_BRIDGE_CALLBACK_ROUTE]["post"]
            op["security"] = []  # the callback token is checked by the handler
            for code in ("403", "422"):  # no role, and the raw body is read by hand
                op["responses"].pop(code, None)
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]


def _register_api_routes(app: FastAPI, ctx: ApiContext) -> None:
    """The contract routes the registered extensions add (``GET /actors/{id}/discord/targets``
    from the Discord app), mounted in registration order at this one point so the contract's
    path order holds."""
    for entry in registry().api_routes():
        entry.mount(app, ctx)


def _register_auth_routes(app: FastAPI, tokens: ServiceTokens) -> None:
    @app.get("/whoami", tags=["auth"], operation_id="whoami")
    def whoami(principal: Caller) -> WhoAmI:
        return WhoAmI(**principal.to_dict())

    @app.get(
        "/service-tokens",
        response_model=TokenList,
        tags=["auth"],
        operation_id="list_service_tokens",
    )
    def list_tokens():
        return {"items": tokens.list()}

    @app.post(
        "/service-tokens",
        status_code=201,
        response_model=IssuedTokenBody,
        tags=["auth"],
        operation_id="issue_service_token",
        responses={422: ERRORS[422]},
    )
    def issue_token(body: TokenIssue, identity: Identity):
        issued = tokens.issue(identity, name=body.name, roles=body.roles, kind=body.kind)
        return {**issued.record, "token": issued.token}

    @app.delete(
        "/service-tokens/{token_id}",
        response_model=TokenRecord,
        tags=["auth"],
        operation_id="revoke_service_token",
        responses={404: ERRORS[404], 409: ERRORS[409]},
    )
    def revoke_token(token_id: str, identity: Identity):
        return tokens.revoke(token_id, identity)


def _register_ops(app: FastAPI, store: StoragePort, node: str) -> None:
    @app.get("/health", tags=["ops"], operation_id="health")
    def health() -> Health:
        return Health(**health_status(store, datetime.now(UTC), node))

    # registered before the definition routes so /machines/{id} cannot shadow it
    @app.get(
        "/machines/status",
        response_model=MachineStatusList,
        tags=["machines"],
        operation_id="machine_statuses",
    )
    def machine_statuses():
        """Per enrolled machine: liveness, load, in-flight steps and queue depth."""
        return {"items": read_models.machine_statuses(store, datetime.now(UTC))}


def _register_migrations(app: FastAPI, store: StoragePort, defs: Definitions) -> None:
    """Admin data migrations; registered before the definition routes (no ``/rules/{id}`` clash)."""

    @app.post(
        "/rules/migrate-typeless",
        response_model=TypelessMigration,
        tags=["rules"],
        operation_id="migrate_typeless_rules",
    )
    def migrate_typeless(identity: Identity, body: MigrateRequest | None = None):
        """List event rules with no event type; ``apply`` disables them (audited, never deleted)."""
        apply = (body or MigrateRequest()).apply
        rules = disable_typeless_event_rules(
            store, lambda rid: defs.set_enabled("rules", rid, False, identity), dry_run=not apply
        )
        return {"rules": rules, "applied": apply}

    @app.post(
        "/rules/migrate-orphans",
        response_model=OrphanMigration,
        tags=["rules"],
        operation_id="migrate_orphan_rules",
    )
    def migrate_orphans(identity: Identity, body: MigrateRequest | None = None):
        """List rules with no workflow; ``apply`` gives each a stepless workflow (D7, audited).

        Rules pointing at a missing or deleted workflow are listed under ``not_adopted`` and
        never written; nothing is deleted.
        """
        apply = (body or MigrateRequest()).apply
        return {**defs.migrate_orphans(identity, apply=apply), "applied": apply}

    @app.post(
        "/workflows/migrate-notes",
        response_model=NotesMigration,
        tags=["workflows"],
        operation_id="migrate_workflow_notes",
    )
    def migrate_notes(identity: Identity, body: MigrateRequest | None = None):
        """List workflows whose description moves to notes; ``apply`` moves it, audited."""
        apply = (body or MigrateRequest()).apply
        return {"workflows": defs.migrate_notes(identity, apply=apply), "applied": apply}

    @app.post(
        "/runs/backfill-ids",
        response_model=BackfillResult,
        tags=["runs"],
        operation_id="backfill_run_ids",
    )
    def backfill_ids(identity: Identity, body: MigrateRequest | None = None):
        """Fill top-level rule_id / workflow_id on legacy run documents."""
        apply = (body or MigrateRequest()).apply
        return {"count": backfill_run_ids(store, dry_run=not apply), "applied": apply}


def _register_variables(app: FastAPI, variables: Variables) -> None:
    """Shared variables; writes need the admin role (the route matrix) and record the caller."""

    @app.get(
        "/variables", response_model=ItemList, tags=["variables"], operation_id="list_variables"
    )
    def list_variables():
        return {"items": variables.list()}

    @app.get(
        "/variables/{name}",
        tags=["variables"],
        operation_id="get_variable",
        responses={404: ERRORS[404], 422: ERRORS[422]},
        response_model=dict[str, Any],
    )
    def get_variable(name: str):
        return variables.get(name)

    @app.put(
        "/variables/{name}",
        tags=["variables"],
        operation_id="set_variable",
        responses={422: ERRORS[422]},
        response_model=dict[str, Any],
    )
    def set_variable(name: str, body: VariableWrite, identity: Identity):
        """Append a new version of the variable (admin only); the version names the caller."""
        return variables.set(name, body.value, identity, body.description)

    @app.post(
        "/variables/{name}/items/add",
        tags=["variables"],
        operation_id="add_variable_item",
        responses={404: ERRORS[404], 409: ERRORS[409], 422: ERRORS[422]},
        response_model=dict[str, Any],
    )
    def add_variable_item(name: str, body: VariableItem, identity: Identity):
        """Add an item to a list variable (admin) with a compare-and-set, so concurrent adds
        all land; already present means no new version (``changed: false``)."""
        return variables.add_item(name, body.item, identity)

    @app.post(
        "/variables/{name}/items/remove",
        tags=["variables"],
        operation_id="remove_variable_item",
        responses={404: ERRORS[404], 409: ERRORS[409], 422: ERRORS[422]},
        response_model=dict[str, Any],
    )
    def remove_variable_item(name: str, body: VariableItem, identity: Identity):
        """Remove an item from a list variable (admin); absent means no new version."""
        return variables.remove_item(name, body.item, identity)

    @app.delete(
        "/variables/{name}",
        tags=["variables"],
        operation_id="delete_variable",
        response_model=VariableDeleteResult,
        responses={404: ERRORS[404], 409: ERRORS[409], 422: ERRORS[422]},
    )
    def delete_variable(name: str, identity: Identity, dry_run: bool = True):
        """Delete the variable (admin); a dry run (the default) writes nothing. Refused (409
        ``variable_in_use``) while a live, enabled rule references it; disabled and
        soft-deleted referrers are listed, not blocking. Applied, a tombstone version keeps
        the history and one audit entry names the caller. No enabled rule can end up
        referencing a deleted variable: the delete re-checks referrers in its transaction,
        and it and every rule write leaving an enabled referrer (create, update, enable,
        restore, import) write the same per-variable guard, so the store serializes them."""
        return variables.delete(name, dry_run=dry_run, identity=identity)

    @app.get(
        "/variables/{name}/history",
        response_model=ItemList,
        tags=["variables"],
        operation_id="variable_history",
        responses={404: ERRORS[404], 422: ERRORS[422]},
    )
    def variable_history(name: str):
        """Every version of the variable, oldest first; after a delete, the last is its
        tombstone (``deleted`` true)."""
        return {"items": variables.history(name)}

    @app.get(
        "/variables/{name}/refs",
        response_model=ItemList,
        tags=["variables"],
        operation_id="variable_refs",
        responses={422: ERRORS[422]},
    )
    def variable_refs(name: str):
        """Live rules whose condition or workflow inputs reference the variable."""
        return {"items": variables.refs(name)}


def _register_actions(app: FastAPI) -> None:
    """The action catalogue, read from the extension registry (viewer, like other reads)."""

    @app.get(
        "/actions/kinds",
        response_model=ActionKindList,
        tags=["actions"],
        operation_id="list_action_kinds",
    )
    def list_action_kinds():
        """Every registered action kind, in catalogue order, with its typed params and the
        hints an editor needs to build its picker (the editor keeps no table of its own)."""
        return {"items": describe_kinds()}


def _register_steps(app: FastAPI) -> None:
    """The builtin catalogue, read from the extension registry (viewer, like other reads)."""

    @app.get(
        "/steps/builtins",
        response_model=BuiltinList,
        tags=["steps"],
        operation_id="list_builtins",
    )
    def list_builtins():
        """Every registered built-in code step, in registration order, with the label and
        typed ports an editor pre-fills (the editor keeps no table of its own)."""
        return {"items": describe_builtins()}


def _register_keysets(app: FastAPI, sets: Keysets) -> None:
    """Keysets: every route is admin (the route matrix); the clear is a dry run by default."""

    @app.get("/keysets", response_model=KeysetList, tags=["keysets"], operation_id="list_keysets")
    def list_keysets():
        """Every set with live keys, with its key count."""
        return {"items": sets.list()}

    @app.get(
        "/keysets/{name}",
        response_model=KeysetShow,
        tags=["keysets"],
        operation_id="show_keyset",
        responses={422: ERRORS[422]},
    )
    def show_keyset(name: str):
        """The live keys of a set with first_seen and expires_at; an unknown set has none."""
        return {"set": name, "items": sets.show(name)}

    @app.post(
        "/keysets/{name}/clear",
        response_model=KeysetClearResult,
        tags=["keysets"],
        operation_id="clear_keyset",
        responses={422: ERRORS[422]},
    )
    def clear_keyset(name: str, identity: Identity, body: KeysetClearRequest | None = None):
        """Forget one key or the whole set; a dry run (the default) only counts. Applied, the
        clear is audited (one entry naming the caller)."""
        req = body or KeysetClearRequest()
        return sets.clear(name, req.key, dry_run=req.dry_run, identity=identity)


def _register_rollouts(app: FastAPI, rollouts: Rollouts) -> None:
    """Rollout documents; reads are viewer, the write is admin (the route matrix's default)."""

    @app.get(
        "/rollouts", response_model=RolloutList, tags=["rollouts"], operation_id="list_rollouts"
    )
    def list_rollouts():
        """Every rollout document, ordered by id (the release version)."""
        return {"items": rollouts.list()}

    @app.get(
        "/rollouts/{id}",
        response_model=Rollout,
        tags=["rollouts"],
        operation_id="get_rollout",
        responses={404: ERRORS[404], 422: ERRORS[422]},
    )
    def get_rollout(id: str):
        return rollouts.get(id)

    @app.put(
        "/rollouts/{id}",
        response_model=Rollout,
        tags=["rollouts"],
        operation_id="put_rollout",
        responses={422: ERRORS[422]},
    )
    def put_rollout(id: str, body: RolloutWrite, identity: Identity):
        """Create or replace the rollout document for release ``id`` (admin, audited)."""
        return rollouts.put(id, body.model_dump(), identity)

    @app.post(
        "/rollouts/{id}/steps/{name}",
        response_model=Rollout,
        tags=["rollouts"],
        operation_id="record_rollout_step",
        responses={409: ERRORS[409], 422: ERRORS[422]},
    )
    def record_rollout_step(id: str, name: str, body: RolloutStepWrite, identity: Identity):
        """Merge one step's outcome into release ``id``'s rollout document, in one
        transaction, creating the document when absent; the server sets ``applied_at``
        (admin, audited). ``resume_requested`` is recorded once: a later record answers 409
        ``step_recorded`` and the first is kept."""
        return rollouts.record_step(id, name, body.model_dump(), identity)

    @app.post(
        "/rollouts/{id}/snapshot",
        response_model=Rollout,
        tags=["rollouts"],
        operation_id="record_rollout_snapshot",
        responses={409: ERRORS[409], 422: ERRORS[422]},
    )
    def record_rollout_snapshot(id: str, body: RolloutSnapshotWrite, identity: Identity):
        """Record release ``id``'s enabled-rule snapshot once: the first wins, and a later
        call answers 409 ``snapshot_recorded`` naming the recorded one (admin, audited)."""
        return rollouts.record_snapshot(id, body.model_dump(), identity)


def _described_workflow(store: StoragePort, ref: Any) -> Mapping[str, Any] | None:
    """The workflow a rule's ``workflow`` reference names, for its description: None without
    a reference, ``{}`` when it is missing or deleted."""
    if not (isinstance(ref, Mapping) and ref.get("id")):
        return None
    found = store.get("workflows", str(ref["id"]))
    return found if found and not found.get("deleted_at") else {}


def _invalid_inputs(exc: RunError) -> JSONResponse:
    """A 422 ``invalid_inputs`` naming each offending input port in ``errors[].path``."""
    # name the offending input port in errors[].path
    details = [
        {
            "path": f"inputs.{d['port']}",
            "code": d.get("code", exc.code),
            "message": exc.message,
        }
        for d in exc.details or ()
        if isinstance(d, dict) and "port" in d
    ]
    return _envelope(422, exc.code, exc.message, details or exc.details)


def _register_runs(
    app: FastAPI,
    store: StoragePort,
    defs: Definitions,
    executor: Executor,
    containment: Containment,
) -> None:
    @app.get("/runs", response_model=RunPage, tags=["runs"], operation_id="list_runs")
    def list_runs(
        status: str | None = None,
        rule_id: str | None = None,
        workflow_id: str | None = None,
        host: Annotated[
            str | None, Query(description="only runs with a step dispatched to this host")
        ] = None,
        limit: int = 100,
        since: Annotated[
            str | None,
            Query(
                description="only runs finished (else last updated) at or after this ISO-8601 "
                "time, oldest finish first, paged by next_cursor"
            ),
        ] = None,
        cursor: Annotated[
            str | None, Query(description="next_cursor of the previous since page")
        ] = None,
    ):
        """Runs, newest created first (``limit`` of them). With ``since`` (or ``cursor``) the
        listing is instead every run finished since then, oldest finish first, one page of
        ``limit`` at a time: ``next_cursor`` names the next page and is null on the last."""
        where = {
            k: v
            for k, v in (("status", status), ("rule_id", rule_id), ("workflow_id", workflow_id))
            if v
        }
        docs = _filter_runs_by_host(store.find(RUNS_COLLECTION, where or None), host)
        return _runs_listing(docs, limit, since, cursor)

    @app.get(
        "/rules/{id}/history",
        response_model=ItemList,
        tags=["rules"],
        operation_id="get_rule_history",
        responses={404: ERRORS[404]},
    )
    def rule_history(id: str, limit: Annotated[int, Query(ge=1, le=500)] = 20):
        """A rule's contextual history, newest first: its runs (``kind: run``) and its
        recorded skips (``kind: decision``: superseded_by, blocked_by_predecessor,
        group_lost, predecessor_failed, with ``by`` naming the responsible rules). A rule
        that waited for a predecessor and then fired shows as its run."""
        defs.get("rules", id)
        runs = [
            {"kind": "run", "at": d.get("created_at"), **_run_summary(d)}
            for d in store.find(RUNS_COLLECTION, {"rule_id": id})
        ]
        skips = [{"kind": "decision", **d} for d in decisions_for(store, id, skips_only=True)]
        merged = sorted(runs + skips, key=lambda item: item.get("at") or "", reverse=True)
        return {"items": merged[:limit]}

    @app.get(
        "/rules/{id}/describe",
        response_model=Description,
        response_model_exclude_none=True,
        tags=["rules"],
        operation_id="describe_rule",
        responses={404: ERRORS[404]},
    )
    def describe_rule_route(id: str):
        """The rule in plain words, from its config only (d19): ``When``, ``If``, ``Run``,
        ``On``, ``Then``, ``On failure``, ``Key`` ... The referenced workflow adds its step
        count, or ``not found`` when it is missing or deleted."""
        rule = defs.get("rules", id)
        workflow = _described_workflow(store, rule.get("workflow"))
        return _description(id, "rule", describe.describe_rule(rule, workflow))

    @app.get(
        "/workflows/{id}/describe",
        response_model=Description,
        response_model_exclude_none=True,
        tags=["workflows"],
        operation_id="describe_workflow",
        responses={404: ERRORS[404]},
    )
    def describe_workflow_route(id: str):
        """The workflow's steps in plain words, from its config only (d19): numbered, a
        loop's body nested one level deeper."""
        workflow = defs.get("workflows", id)
        out = _description(id, "workflow", describe.describe_workflow(workflow))
        out["description"] = str(workflow.get("description") or "")
        out["paragraph"] = workflow_paragraph(workflow, defs.list("rules"))
        return out

    @app.get(
        "/runs/{run_id}",
        tags=["runs"],
        operation_id="get_run",
        responses={404: ERRORS[404]},
        response_model=dict[str, Any],
    )
    def get_run(run_id: str):
        """A run. A step that waits on a culture-agents run carries `agent_run` (its run id,
        machine and record status), joined from the actor's record; read only, no token."""
        doc = store.get(RUNS_COLLECTION, run_id)
        if doc is None:
            raise NotFound(f"run {run_id!r} does not exist")
        return with_agent_runs(store, doc)

    @app.post(
        "/runs",
        status_code=201,
        tags=["runs"],
        operation_id="start_run",
        responses=ERRORS,
        response_model=dict[str, Any],
    )
    def start_run(body: RunStart, identity: Identity):
        return executor.start_from_store(
            body.rule_id, trigger=body.trigger, upstream=body.upstream, identity=identity
        )

    @app.post(
        "/workflows/{workflow_id}/run",
        status_code=201,
        tags=["runs"],
        operation_id="run_workflow",
        responses=ERRORS,
        response_model=dict[str, Any],
    )
    def run_workflow(workflow_id: str, identity: Identity, body: WorkflowRun | None = None):
        try:
            return executor.start_workflow(workflow_id, (body or WorkflowRun()).inputs, by=identity)
        except RunError as exc:
            if exc.code != "invalid_inputs":
                raise
            return _invalid_inputs(exc)

    @app.post(
        "/runs/{run_id}/cancel",
        tags=["runs"],
        operation_id="cancel_run",
        responses=ERRORS,
        response_model=dict[str, Any],
    )
    def cancel_run(run_id: str, identity: Identity, body: RunCancel | None = None):
        return containment.cancel(run_id, identity, (body or RunCancel()).reason)

    @app.post(
        "/rules/{rule_id}/stop-runs",
        tags=["runs"],
        operation_id="stop_rule_runs",
        response_model=StopRunsResult,
        responses=ERRORS,
    )
    def stop_rule_runs(rule_id: str, identity: Identity, body: StopRunsRequest | None = None):
        """d17: cancel every active run of a **disabled** rule (409 ``rule_enabled`` while it is
        enabled). ``apply: false`` (the default) lists them only. Each run is cancelled through
        ``POST /runs/{run_id}/cancel``'s path (status ``cancelled``, audited ``runs.cancel``),
        so it pushes nothing more and hands nothing back; runs on any node are included.
        Idempotent: once none are active it cancels nothing."""
        req = body or StopRunsRequest()
        return containment.stop_rule_runs(rule_id, identity, apply=req.apply, reason=req.reason)


def _register_controls(app: FastAPI, store: StoragePort, containment: Containment) -> None:
    def state() -> Controls:
        return Controls(paused=is_paused(store), drained=sorted(drained_machines(store)))

    @app.get("/controls", response_model=Controls, tags=["controls"], operation_id="get_controls")
    def get_controls():
        return state()

    @app.post(
        "/controls/pause",
        response_model=Controls,
        tags=["controls"],
        operation_id="pause_engine",
        responses={409: ERRORS[409]},
    )
    def pause(identity: Identity):
        containment.pause(identity)
        return state()

    @app.post(
        "/controls/resume",
        response_model=Controls,
        tags=["controls"],
        operation_id="resume_engine",
        responses={409: ERRORS[409]},
    )
    def resume(identity: Identity):
        containment.resume(identity)
        return state()

    @app.post(
        "/machines/{name}/drain",
        response_model=Controls,
        tags=["controls"],
        operation_id="drain_machine",
        responses={409: ERRORS[409]},
    )
    def drain(name: str, identity: Identity):
        containment.drain(name, identity)
        return state()

    @app.post(
        "/machines/{name}/undrain",
        response_model=Controls,
        tags=["controls"],
        operation_id="undrain_machine",
        responses={409: ERRORS[409]},
    )
    def undrain(name: str, identity: Identity):
        containment.undrain(name, identity)
        return state()


def _register_exchange(
    app: FastAPI, store: StoragePort, defs: Definitions, targets: Mapping[str, RepoTarget]
) -> None:
    def repo_target(name: str) -> RepoTarget:
        target = targets.get(name)
        if target is None:
            raise NotFound(f"repo {name!r} is not configured", code="repo_not_found")
        return target

    @app.get(
        "/export",
        response_model=ExportResult,
        tags=["exchange"],
        operation_id="export_definitions",
        responses={422: ERRORS[422]},
    )
    def export(format: str = "json"):
        return {"format": format, "files": defs.export_files(format)}

    @app.post(
        "/export",
        response_model=RepoExportResult,
        tags=["exchange"],
        operation_id="export_to_repo",
        responses={404: ERRORS[404], 422: ERRORS[422]},
    )
    def export_to_repo(body: RepoExportRequest, identity: Identity):
        """Write live definitions into a configured repository; dry-run unless `apply`."""
        return defs.export_to_repo(
            repo_target(body.repo),
            identity,
            fmt=body.format,
            directory=body.directory,
            apply=body.apply,
            push=body.push,
        )

    @app.get("/repos", response_model=RepoList, tags=["exchange"], operation_id="list_repos")
    def list_repos():
        """The definition repositories this server is configured with (CULTURE_RULES_REPOS)."""
        return {"items": [t.to_dict() for t in targets.values()]}

    @app.post(
        "/replay",
        tags=["rules"],
        operation_id="replay_rules",
        response_model=dict[str, Any],
        responses={422: ERRORS[422]},
    )
    def replay(body: ReplayRequest):
        """Replay recorded events through matching; reports would-fire runs, executes nothing."""
        rules, workflows = defs.rule_set()
        try:
            report = replay_engine.replay(
                store, rules, workflows=workflows, rule_id=body.rule_id, limit=body.limit
            )
        except replay_engine.ReplayError as exc:
            return _envelope(422, "replay_invalid", str(exc))
        return report.to_dict()

    @app.post(
        "/import",
        response_model=ImportPlan,
        tags=["exchange"],
        operation_id="import_definitions",
        responses={409: ERRORS[409], 422: ERRORS[422]},
    )
    def import_definitions(body: ImportRequest, principal: Caller):
        if (body.files is None) == (body.repo is None):
            raise Invalid(
                "give exactly one of `files` or `repo`",
                [{"path": "repo", "code": "one_source", "message": "files xor repo"}],
            )
        if body.repo is not None:
            files = defs.repo_files(repo_target(body.repo), directory=body.directory, ref=body.ref)
        else:
            files = body.files or {}
        guards.check_import(principal, files)
        actor_guards.check_import(store, files)
        return defs.import_files(
            files, principal.identity, apply=body.apply, check=guards.save_check(principal)
        )


def _register_asks(app: FastAPI, store: StoragePort, answer_ask: AnswerAsk) -> None:
    @app.get("/asks", response_model=AskList, tags=["asks"], operation_id="list_asks")
    def list_asks(
        run_id: str | None = None,
        status_: Annotated[
            str | None, Query(alias="status", description="open | answered | expired")
        ] = None,
    ):
        if status_ is not None and status_ not in read_models.ASK_STATUSES:
            raise Invalid(
                f"unknown ask status {status_!r}",
                [{"path": "status", "code": "unknown", "message": status_}],
            )
        return {"items": read_models.list_asks(store, run_id=run_id, status=status_)}

    @app.post(
        "/asks/{ask_id}/answer",
        tags=["asks"],
        operation_id="answer_ask",
        responses={
            404: {"model": ErrorEnvelope, "description": "No such ask"},
            409: {"model": ErrorEnvelope, "description": "Already answered or expired"},
            422: {"model": ErrorEnvelope, "description": "Answer not one of the options"},
        },
        response_model=dict[str, Any],
    )
    def answer(ask_id: str, body: AskAnswer, identity: Identity):
        result = answer_ask(store, ask_id, body.answer, identity)
        return result if isinstance(result, dict) else {"ok": True}


def _register_stream(app: FastAPI, store: StoragePort) -> None:
    @app.get(
        "/events/stream",
        tags=["events"],
        operation_id="stream_events",
        response_model=None,
        responses={
            200: {
                "description": "Server-sent events: one `change` event per committed write",
                "content": {"text/event-stream": {"schema": {"type": "string"}}},
            },
            422: ERRORS[422],
        },
    )
    def stream(
        collections: Annotated[
            str, Query(description="Comma-separated collections; default: all streamable")
        ] = "",
        after: Annotated[
            str | None, Query(description="JSON cursor map (an earlier event id) to resume from")
        ] = None,
        last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
        max_events: Annotated[int | None, Query(ge=1)] = None,
        max_seconds: Annotated[float, Query(gt=0, le=3600)] = 300.0,
    ):
        names = [c.strip() for c in collections.split(",") if c.strip()] or list(events.STREAMABLE)
        unknown = [c for c in names if c not in events.STREAMABLE]
        if unknown:
            raise Invalid(
                f"unknown collections: {', '.join(unknown)}",
                [{"path": "collections", "code": "unknown", "message": c} for c in unknown],
            )
        try:
            cursors = events.parse_cursors(after or last_event_id)
        except ValueError as exc:
            raise Invalid(str(exc), [{"path": "after", "code": "cursor", "message": str(exc)}])
        return StreamingResponse(
            events.stream_changes(
                store, names, cursors, max_events=max_events, max_seconds=max_seconds
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": NO_STORE, "X-Accel-Buffering": "no"},
        )


def _description(id: str, kind: str, entries: list[dict[str, Any]]) -> dict[str, Any]:
    return {"id": id, "kind": kind, "lines": describe.render(entries), "entries": entries}


_DISABLE_RULE_NOTE = (
    "Disable the rule. The answer is the stored rule plus `active_runs` (its non-terminal "
    "runs, oldest first, at most 50, each `{id, status, started_at}`) and "
    "`active_runs_total`. Disabling never stops those runs: offer "
    "`POST /rules/{id}/stop-runs` to cancel them (d17); left running, a push step still "
    "refuses with `rule_disabled`."
)
_UPDATE_RULE_NOTE = (
    "Replace the rule. A save that switches an enabled rule off answers `active_runs` and "
    "`active_runs_total` too, as `POST /rules/{id}/disable` does (d17)."
)


_WORKFLOW_REVISION_NOTE = (
    "Replace the workflow. The body is the definition plus `expected_revision`: the "
    "`revision` the workflow had when it was read (a document stored before revisions "
    "existed reads as 0). The update writes only when it equals the stored revision, "
    "checked inside the write's transaction, and the stored revision becomes that plus "
    "one. A missing or stale `expected_revision` is 409 `revision_conflict`, whose one "
    "error entry carries `current_revision`; nothing is written. `revision` itself is "
    "server-owned: a body carrying it is 422."
)
_WORKFLOW_READ_NOTE = (
    "Each workflow carries `revision` beside its definition: server-owned metadata, "
    "bumped on every write (create 1, then stored + 1). Send it back as "
    "`expected_revision` on `PUT /workflows/{id}`; never inside the definition."
)


def _update_note(kind: str) -> str | None:
    return {"rules": _UPDATE_RULE_NOTE, "workflows": _WORKFLOW_REVISION_NOTE}.get(kind)


def _with_active_runs(store: StoragePort, doc: dict[str, Any]) -> dict[str, Any]:
    """The stored rule plus its active runs: what a disable offers to stop (d17).

    Response-only fields: they are never stored, and a client saving the rule back drops them.
    """
    listed, total = active_runs(store, doc["id"])
    return {**doc, "active_runs": listed, "active_runs_total": total}


def _toggle_handler(kind: str, defs: Definitions, store: StoragePort, flag: bool):
    """The enable or disable route handler for ``kind``. An actor's enable is refused
    ``model_taken`` and its disable ``actor_in_use`` (unless ``force``); a rule's disable
    lists its active runs (d17)."""
    if kind == "actors" and flag:

        def enable_actor(id: str, identity: Identity):
            actor_guards.check_enable(store, kind, id)
            return defs.set_enabled(kind, id, True, identity)

        return enable_actor
    if kind == "actors":

        def disable_actor(id: str, identity: Identity, force: bool = False):
            actor_guards.check_disable(store, kind, id, force)
            return defs.set_enabled(kind, id, False, identity)

        return disable_actor

    def toggle(id: str, identity: Identity, _flag: bool = flag):
        doc = defs.set_enabled(kind, id, _flag, identity)
        return _with_active_runs(store, doc) if kind == "rules" and not _flag else doc

    return toggle


def _delete_handler(kind: str, defs: Definitions, life: Lifecycle, store: StoragePort):
    """The soft-delete route handler for ``kind``: a rule other rules reference is refused,
    and so is an actor enabled workflows or rules use (``actor_in_use``, unless ``force``)."""
    if kind == "actors":

        def delete_actor(id: str, identity: Identity, force: bool = False):
            defs.get(kind, id)
            actor_guards.check_delete(store, kind, id, force)
            return life.soft_delete(kind, id, identity)

        return delete_actor

    def delete(id: str, identity: Identity):
        defs.get(kind, id)
        defs.guard_unreferenced(kind, id)
        return life.soft_delete(kind, id, identity)

    return delete


def _register_kind(
    app: FastAPI,
    kind: str,
    defs: Definitions,
    life: Lifecycle,
    store: StoragePort,
    audit: AuditLog,
) -> None:
    """The same six routes for every definition kind (rules, workflows, actors, machines)."""
    tag = [kind]
    one = kind[:-1]
    path = f"/{kind}/{{id}}"

    read_note = _WORKFLOW_READ_NOTE if kind == "workflows" else None

    @app.get(
        f"/{kind}",
        response_model=ItemList,
        tags=tag,
        operation_id=f"list_{kind}",
        description=read_note,
    )
    def list_items(include_deleted: bool = False):
        return {"items": defs.list(kind, include_deleted=include_deleted)}

    @app.post(
        f"/{kind}",
        status_code=201,
        tags=tag,
        operation_id=f"create_{one}",
        responses={409: ERRORS[409], 422: ERRORS[422]},
        response_model=dict[str, Any],
    )
    def create(body: dict[str, Any], principal: Caller):
        guards.check_definition(principal, kind, body)
        actor_guards.check_save(store, kind, body)
        return defs.create(kind, body, principal.identity, check=guards.save_check(principal))

    @app.get(
        path,
        tags=tag,
        operation_id=f"get_{one}",
        responses={404: ERRORS[404]},
        response_model=dict[str, Any],
        description=read_note,
    )
    def get_item(id: str):
        return defs.get(kind, id)

    @app.put(
        path,
        tags=tag,
        operation_id=f"update_{one}",
        responses=ERRORS,
        response_model=dict[str, Any],
        description=_update_note(kind),
    )
    def update(id: str, body: dict[str, Any], principal: Caller):
        guards.check_definition(principal, kind, body)
        actor_guards.check_save(store, kind, body, id)
        before = store.get(kind, id) if kind == "rules" else None
        doc = defs.update(kind, id, body, principal.identity, check=guards.save_check(principal))
        if (
            before is not None
            and before.get("enabled") is not False
            and doc.get("enabled") is False
        ):
            return _with_active_runs(store, doc)  # this save switched the rule off (d17)
        return doc

    for verb, flag in (("enable", True), ("disable", False)):
        app.post(
            f"{path}/{verb}",
            tags=tag,
            operation_id=f"{verb}_{one}",
            responses=ERRORS,
            response_model=dict[str, Any],
            description=_DISABLE_RULE_NOTE if (kind, flag) == ("rules", False) else None,
        )(_toggle_handler(kind, defs, store, flag))

    app.delete(
        path,
        tags=tag,
        operation_id=f"delete_{one}",
        responses=ERRORS,
        response_model=dict[str, Any],
    )(_delete_handler(kind, defs, life, store))

    @app.post(
        f"{path}/restore",
        tags=tag,
        operation_id=f"restore_{one}",
        responses=ERRORS,
        response_model=dict[str, Any],
    )
    def restore(id: str, identity: Identity):
        defs.get(kind, id)
        actor_guards.check_restore(store, kind, id)
        return defs.restore(kind, id, identity, life)  # variables defined + d7, guarded

    @app.post(
        f"{path}/purge",
        tags=tag,
        operation_id=f"purge_{one}",
        response_model=PurgeResult,
        responses=ERRORS,
    )
    def purge(id: str, identity: Identity, body: PurgeRequest | None = None):
        defs.get(kind, id)
        defs.guard_unreferenced(kind, id)
        # the middleware already required the admin role for this route
        admin_life = Lifecycle(store, audit, admins=(identity,))
        result = admin_life.purge(kind, id, identity, apply=(body or PurgeRequest()).apply)
        return {"collection": result.collection, "id": result.id, "applied": result.applied}
