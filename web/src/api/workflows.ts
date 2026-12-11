/**
 * Workflows-tab API calls and types, built on client.ts's shared `request`,
 * `getJson` and `items` helpers. Shapes follow the committed
 * api/openapi.json and schemas/workflow.schema.json; run documents follow
 * the engine's persisted run state (culture_rules/engine/runs.py
 * `_new_state`). Every call here is a route in api/openapi.json.
 */
import { ApiError, getJson, items, listRuns, query, request } from "./client";
import type {
  ExportResult,
  ImportPlan,
  Placement,
  PurgeResult,
  Repo,
  RepoExportResult,
} from "./types";

export type {
  ExportResult,
  ImportChange,
  ImportPlan,
  PurgeResult,
  Repo,
  RepoExportResult,
} from "./types";

export type PortType = "string" | "number" | "integer" | "boolean" | "object" | "array" | "any";

export const PORT_TYPES: readonly PortType[] = [
  "string",
  "number",
  "integer",
  "boolean",
  "object",
  "array",
  "any",
];

export type StepKind = "logic" | "ai" | "code" | "actor_task" | "for_each" | "retry_until";

export const STEP_KINDS: readonly StepKind[] = [
  "logic",
  "ai",
  "code",
  "actor_task",
  "for_each",
  "retry_until",
];

/** A typed input or output port (workflow.schema.json `Port`). */
export interface Port {
  name: string;
  type?: PortType;
  required?: boolean;
  description?: string;
}

/** `RetryPolicy` (model/common.py): attempts >= 1, backoff_s >= 0, multiplier >= 1. */
export interface Retry {
  max_attempts?: number;
  backoff_s?: number;
  backoff_multiplier?: number;
}

export interface Step {
  id: string;
  name?: string;
  description?: string;
  notes?: string;
  kind: StepKind;
  inputs?: Port[];
  outputs?: Port[];
  placement?: Placement | null;
  timeout_s?: number | null;
  retry?: Retry | null;
  config?: Record<string, unknown>;
  max_iterations?: number | null;
  body?: Step[];
  enabled?: boolean;
}

/** Port-to-port wiring; `source` may be `inputs` (the workflow's inputs). */
export interface WorkflowEdge {
  source: string;
  source_port: string;
  target: string;
  target_port: string;
}

export interface WorkflowOutput {
  name: string;
  type?: PortType;
  /** inputs.<n>, vars.<n> or steps.<id>.outputs.<port> */
  source?: string | null;
}

/** A full workflow definition (schemas/workflow.schema.json). */
export interface WorkflowDef {
  id: string;
  name: string;
  description?: string;
  notes?: string;
  version?: number;
  inputs?: Port[];
  variables?: { name: string; type?: PortType; default?: unknown }[];
  steps?: Step[];
  edges?: WorkflowEdge[];
  outputs?: WorkflowOutput[];
  enabled?: boolean;
  schema_version?: string;
  /**
   * Server-owned metadata beside the definition (never inside a PUT body): bumped on every
   * write. A save sends the one it read as `expected_revision`.
   */
  revision?: number;
  /** Tombstone fields: set on a soft-deleted definition (listed with `include_deleted`). */
  deleted_at?: string | null;
  deleted_by?: string | null;
  restorable_until?: string | null;
}

/** The fields of schemas/workflow.schema.json; a PUT body carries only these. */
export const WORKFLOW_FIELDS = [
  "id",
  "name",
  "description",
  "notes",
  "version",
  "inputs",
  "variables",
  "steps",
  "edges",
  "outputs",
  "enabled",
  "schema_version",
] as const;

export interface Actor {
  id: string;
  name?: string;
  kind?: string;
  machine?: string | null;
  harness?: string | null;
  model?: string | null;
  capabilities?: string[];
  /** Only the runner commands are read here (see api/actors.ts for the full shape). */
  params?: { commands?: Record<string, { argv?: string[]; params?: Record<string, string> }> } & Record<string, unknown>;
  enabled?: boolean;
}

/**
 * The culture-agents run a step dispatched through the run-agent actor: the record of its
 * latest attempt, joined onto the step by `GET /runs/{id}` (server/run_view.py). Never a token.
 */
export interface AgentRunRecord {
  /** The core's run id; null while the submit has no answer that names the run. */
  agent_run_id: string | null;
  /** The record's status: `submitting`, `submitted` or `terminal`. */
  status: string;
  /** Once terminal: the run's end (`succeeded`, `failed`, …) or why there is none (`not_submitted`, `abandoned`). */
  terminal_state: string | null;
  machine?: string | null;
  actor?: string | null;
  attempt?: number | null;
}

/** One step's persisted state inside a run document. */
export interface RunStepState {
  key: string;
  def: string;
  loop?: unknown;
  status: string;
  attempt?: number;
  host: string | null;
  inputs?: Record<string, unknown> | null;
  outputs?: Record<string, unknown> | null;
  error?: unknown;
  /** Only on a step that dispatched a culture-agents run. */
  agent_run?: AgentRunRecord | null;
}

/** `GET /runs/{id}`: the persisted run document. */
export interface RunDoc {
  id: string;
  status: string;
  /** Top-level copies of the pinned ids; a direct workflow run's rule id is `adhoc:<workflow id>`. */
  rule_id?: string | null;
  workflow_id?: string | null;
  rule?: { id: string } | null;
  workflow?: { id: string; version?: number; definition?: WorkflowDef } | null;
  steps: RunStepState[];
  /** Workflow inputs, type-checked at start. */
  inputs?: Record<string, unknown> | null;
  /** The workflow's explicitly exported outputs; null until the run finishes. */
  outputs?: Record<string, unknown> | null;
  started_by?: string | null;
  created_at?: string | null;
  finished_at?: string | null;
  error?: unknown;
}

const enc = encodeURIComponent;

export interface ListWorkflowDefsOptions {
  /** Also list soft-deleted definitions (`GET /workflows?include_deleted=true`). */
  includeDeleted?: boolean;
}

export const listWorkflowDefs = (opts: ListWorkflowDefsOptions = {}, signal?: AbortSignal) =>
  items<WorkflowDef>(
    `/workflows${query({ include_deleted: opts.includeDeleted ? "true" : undefined })}`,
    signal,
  );

export const getWorkflowDef = (id: string, signal?: AbortSignal) =>
  getJson<WorkflowDef>(`/workflows/${enc(id)}`, signal);

/**
 * `PUT /workflows/{id}`: replace the definition (only schema fields are sent) if it is still at
 * `expectedRevision`, the `revision` the caller read. A stale one is a 409 `revision_conflict`
 * (see `isRevisionConflict`); the answer carries the new `revision`.
 */
export const putWorkflowDef = (def: WorkflowDef, expectedRevision: number, signal?: AbortSignal) =>
  request<WorkflowDef>(
    "PUT",
    `/workflows/${enc(def.id)}`,
    { ...def, expected_revision: expectedRevision },
    signal,
  );

/** What a save that lost the race to another writer tells the person. */
export const REVISION_CONFLICT_MESSAGE = "This workflow changed since you opened it";

/** The save was refused because the workflow changed since it was read (409 `revision_conflict`). */
export const isRevisionConflict = (err: unknown): boolean =>
  err instanceof ApiError && err.status === 409 && err.code === "revision_conflict";

/** `POST /workflows`: create a definition; a 409 means the id is taken (deleted ones included). */
export const createWorkflowDef = (def: WorkflowDef, signal?: AbortSignal) =>
  request<WorkflowDef>("POST", "/workflows", def, signal);

/** `POST /workflows/{id}/enable|disable`: answers the stored definition. */
export const setWorkflowEnabled = (id: string, enabled: boolean, signal?: AbortSignal) =>
  request<WorkflowDef>("POST", `/workflows/${enc(id)}/${enabled ? "enable" : "disable"}`, undefined, signal);

/** `DELETE /workflows/{id}`: a soft delete, even while a rule still uses it; `restoreWorkflowDef` undoes it. */
export const deleteWorkflowDef = (id: string, signal?: AbortSignal) =>
  request<unknown>("DELETE", `/workflows/${enc(id)}`, undefined, signal);

/** `POST /workflows/{id}/restore`: bring a soft-deleted definition back. */
export const restoreWorkflowDef = (id: string, signal?: AbortSignal) =>
  request<WorkflowDef>("POST", `/workflows/${enc(id)}/restore`, undefined, signal);

/**
 * `POST /workflows/{id}/run`: run a workflow directly, with no rule of its own. Answers the
 * run document (201). Errors are `ApiError`: 422 `invalid_inputs` (errors[].path is
 * `inputs.<port>`), 404 `workflow_not_found`, 409 `not_fireable` (deleted or disabled).
 */
export const runWorkflow = (
  id: string,
  inputs: Record<string, unknown> = {},
  signal?: AbortSignal,
) => request<RunDoc>("POST", `/workflows/${enc(id)}/run`, { inputs }, signal);

/** `POST /workflows/{id}/purge` (admin): a dry-run check unless `apply`, which removes it for good. */
export const purgeWorkflow = (id: string, apply: boolean, signal?: AbortSignal) =>
  request<PurgeResult>("POST", `/workflows/${enc(id)}/purge`, { apply }, signal);

export const listActors = (signal?: AbortSignal) => items<Actor>("/actors", signal);

/** `GET /runs?workflow_id=`: the most recent runs of one workflow. */
export const listWorkflowRuns = async (workflowId: string, limit = 50, signal?: AbortSignal) =>
  // The server filters; the client re-checks so a stale server cannot mix workflows.
  (await listRuns({ workflow_id: workflowId, limit }, signal)).filter((r) => r.workflow_id === workflowId);

export const getRun = (id: string, signal?: AbortSignal) =>
  getJson<RunDoc>(`/runs/${enc(id)}`, signal);

/** `POST /runs`: start a run of a rule (a workflow runs through the rule that uses it). */
export const startRun = (ruleId: string, signal?: AbortSignal) =>
  request<RunDoc>("POST", "/runs", { rule_id: ruleId }, signal);

/** `GET /export?format=`: every live definition as `<kind>/<id>.<ext>` -> text. */
export const exportDefinitions = (format = "json", signal?: AbortSignal) =>
  getJson<ExportResult>(`/export?format=${enc(format)}`, signal);

/** `POST /import`: a dry-run plan unless `apply` is true. */
export const importDefinitions = (
  files: Record<string, string>,
  apply: boolean,
  signal?: AbortSignal,
) => request<ImportPlan>("POST", "/import", { files, apply }, signal);

/** `GET /repos`: the definition repositories the server is configured with. */
export const listRepos = (signal?: AbortSignal) => items<Repo>("/repos", signal);

/** `POST /export` into a configured repository: a dry-run plan unless `apply` (then a commit). */
export const exportToRepo = (repo: string, apply: boolean, signal?: AbortSignal) =>
  request<RepoExportResult>("POST", "/export", { repo, apply }, signal);

/** `POST /import` from a configured repository: a dry-run plan unless `apply`. */
export const importFromRepo = (repo: string, apply: boolean, signal?: AbortSignal) =>
  request<ImportPlan>("POST", "/import", { repo, apply }, signal);
