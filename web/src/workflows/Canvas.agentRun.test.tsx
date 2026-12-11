import { render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentRunRecord, RunDoc, WorkflowDef } from "../api/workflows";
import { MACHINES } from "../fixtures/rules-fixture";
import { DOMMatrixStub, MeasuringResizeObserver, useMeasuredLayout } from "../test/reactFlow";
import WorkflowCanvas, { type CanvasProps } from "./Canvas";
import { agentRunLabel, agentRunOf, agentRunSteps, agentRunWords, loopAgentRuns, runOverlay } from "./model";

useMeasuredLayout();

/** One step that runs as a culture-agents run, on thor. */
const AGENT_WF: WorkflowDef = {
  id: "agent-wf",
  name: "Agent work",
  version: 1,
  inputs: [{ name: "instruction", type: "string" }],
  steps: [
    {
      id: "work",
      name: "Work",
      kind: "actor_task",
      placement: { machine: "thor" },
      inputs: [{ name: "instruction", type: "string" }],
      outputs: [{ name: "run_id", type: "string" }],
    },
  ],
  edges: [{ source: "inputs", source_port: "instruction", target: "work", target_port: "instruction" }],
  outputs: [],
};

const RUN_ID = "thor-culture-agents.run.01JDQ5V7M2K8X9Y0Z1A2B3C000";

function runWith(status: string, agent: AgentRunRecord | null): RunDoc {
  return {
    id: "run-a",
    status: "running",
    steps: [{ key: "work", def: "work", status, attempt: 1, host: "thor", agent_run: agent }],
  };
}

const record = (over: Partial<AgentRunRecord>): AgentRunRecord => ({
  agent_run_id: null,
  status: "submitting",
  terminal_state: null,
  machine: "thor",
  actor: "runs-agent",
  attempt: 1,
  ...over,
});

function props(run: RunDoc, workflow: WorkflowDef = AGENT_WF): CanvasProps {
  return {
    workflow,
    machines: MACHINES,
    actors: [],
    overlay: runOverlay(run),
    selected: null,
    onSelect: vi.fn(),
    onToggle: vi.fn(),
    onPlacement: vi.fn(),
    onEdit: vi.fn(),
    onDelete: vi.fn(),
    onAddStep: vi.fn(),
    onOpenIo: vi.fn(),
    onConnect: vi.fn(),
    onRefused: vi.fn(),
  };
}

const canvas = () => screen.getByRole("region", { name: "Workflow canvas" });
const card = (name = "Work") => within(canvas()).getByRole("group", { name });
const agentLine = (name = "Work") => card(name).querySelector(".wf-card__agent");
const runIdCode = (name = "Work") => card(name).querySelector("code.wf-card__agent-id");

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", MeasuringResizeObserver);
  vi.stubGlobal("DOMMatrixReadOnly", DOMMatrixStub);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("a step's culture-agents run on the run's canvas", () => {
  it("submitting with no run id yet says so plainly, with no id", async () => {
    render(<WorkflowCanvas {...props(runWith("blocked", record({})))} />);
    await waitFor(() => expect(agentLine()).not.toBeNull());
    expect(agentLine()).toHaveAttribute("data-agent-run-status", "submitting");
    expect(agentLine()).toHaveTextContent("agent run");
    expect(agentLine()).toHaveTextContent("submitting, no run id yet");
    expect(runIdCode()).toBeNull();
  });

  it("submitted shows the run id as selectable monospace text and the status", async () => {
    render(
      <WorkflowCanvas {...props(runWith("waiting", record({ agent_run_id: RUN_ID, status: "submitted" })))} />,
    );
    await waitFor(() => expect(agentLine()).not.toBeNull());
    const id = runIdCode();
    expect(id).not.toBeNull();
    expect(id).toHaveTextContent(RUN_ID);
    expect(id).toHaveClass("wf-card__agent-id", "nodrag", "nopan"); // selecting it never drags the card
    expect(agentLine()).toHaveAttribute("data-agent-run-status", "submitted");
    expect(card().querySelector(".wf-card__agent-state")).toHaveTextContent(/^submitted$/);
    expect(card()).toHaveTextContent("waiting on thor");
  });

  it("terminal shows the run id and its terminal state", async () => {
    const done = record({ agent_run_id: RUN_ID, status: "terminal", terminal_state: "timed_out" });
    render(<WorkflowCanvas {...props(runWith("failed", done))} />);
    await waitFor(() => expect(agentLine()).not.toBeNull());
    expect(runIdCode()).toHaveTextContent(RUN_ID);
    expect(card().querySelector(".wf-card__agent-state")).toHaveTextContent("terminal · timed_out");
  });

  it("the visible label is the term and the id itself its value: no aria-label replaces it", async () => {
    render(
      <WorkflowCanvas {...props(runWith("waiting", record({ agent_run_id: RUN_ID, status: "submitted" })))} />,
    );
    await waitFor(() => expect(agentLine()).not.toBeNull());
    expect(agentLine()?.tagName).toBe("DL");
    expect(within(card()).getByRole("term")).toHaveTextContent(/^agent run$/);
    const values = within(card()).getAllByRole("definition");
    expect(values.map((v) => v.textContent)).toEqual([RUN_ID, "submitted"]);
    expect(runIdCode()).not.toHaveAttribute("aria-label");
    expect(runIdCode()).not.toHaveAttribute("aria-labelledby");
  });

  it("a step with no agent_run shows no agent line", async () => {
    render(<WorkflowCanvas {...props(runWith("running", null))} />);
    await waitFor(() => expect(card()).toHaveTextContent("running on thor"));
    expect(agentLine()).toBeNull();
  });
});

describe("agentRunOf and agentRunWords", () => {
  it("read the record's fields and never invent an id", () => {
    expect(agentRunOf({})).toBeNull();
    expect(agentRunOf({ agent_run: null })).toBeNull();
    expect(agentRunOf({ agent_run: record({ agent_run_id: "" }) })).toEqual({
      runId: null,
      status: "submitting",
      terminalState: null,
    });
  });

  it("words for each state", () => {
    expect(agentRunWords({ runId: null, status: "submitting", terminalState: null })).toBe(
      "submitting, no run id yet",
    );
    expect(agentRunWords({ runId: RUN_ID, status: "submitted", terminalState: null })).toBe("submitted");
    expect(agentRunWords({ runId: RUN_ID, status: "terminal", terminalState: "succeeded" })).toBe(
      "terminal · succeeded",
    );
    expect(agentRunWords({ runId: null, status: "terminal", terminalState: "not_submitted" })).toBe(
      "terminal · not_submitted",
    );
    expect(agentRunWords({ runId: null, status: "terminal", terminalState: null })).toBe("terminal");
  });
});

/** A for_each loop whose body step runs as a culture-agents run, three iterations so far. */
const LOOP_WF: WorkflowDef = {
  id: "loop-wf",
  name: "Agent loop",
  version: 1,
  inputs: [],
  steps: [
    {
      id: "each",
      name: "Each",
      kind: "for_each",
      body: [{ id: "body", name: "Body", kind: "actor_task", placement: { actor: "runs-agent" } }],
    },
  ],
  edges: [],
  outputs: [],
};

const loopRunId = (i: number) => `thor-culture-agents.run.01JDQ5V7M2K8X9Y0Z1A2B3C00${i}`;

function loopRun(): RunDoc {
  const iteration = (i: number, status: string, agent: AgentRunRecord) => ({
    key: `each[${i}]/body`,
    def: "body",
    loop: { parent: "each", iteration: i },
    status,
    attempt: 1,
    host: "thor",
    agent_run: agent,
  });
  const done = (i: number) =>
    record({ agent_run_id: loopRunId(i), status: "terminal", terminal_state: "succeeded" });
  return {
    id: "run-loop",
    status: "running",
    steps: [
      { key: "each", def: "each", status: "running", attempt: 1, host: "thor" },
      iteration(0, "succeeded", done(0)),
      iteration(2, "waiting", record({ agent_run_id: loopRunId(2), status: "submitted" })),
      iteration(1, "succeeded", done(1)),
    ],
  };
}

describe("a loop's culture-agents runs", () => {
  it("the loop's card shows its latest iteration's run and how many there were", async () => {
    render(<WorkflowCanvas {...props(loopRun(), LOOP_WF)} />);
    await waitFor(() => expect(agentLine("Each")).not.toBeNull());
    expect(card("Each").querySelector(".wf-card__agent-label")).toHaveTextContent(/^agent run 3 of 3$/);
    expect(runIdCode("Each")).toHaveTextContent(loopRunId(2));
    expect(card("Each").querySelector(".wf-card__agent-state")).toHaveTextContent(/^submitted$/);
  });

  it("loopAgentRuns counts every iteration and keeps the latest, by iteration not by order", () => {
    const found = loopAgentRuns(loopRun().steps);
    expect([...found.keys()]).toEqual(["each"]);
    const latest = found.get("each") ?? null;
    expect(latest).not.toBeNull();
    if (latest === null) return;
    expect(latest.runId).toBe(loopRunId(2));
    expect(latest.loop).toEqual({ count: 3, iteration: 2 });
    expect(agentRunLabel(latest)).toBe("agent run 3 of 3");
    expect(agentRunSteps(runOverlay(loopRun()))).toEqual(new Set(["each"]));
  });

  it("a loop whose iterations dispatched no run shows no agent line", () => {
    const run = loopRun();
    const bare = run.steps.map((st) => ({ ...st, agent_run: null }));
    expect(loopAgentRuns(bare).size).toBe(0);
    expect(runOverlay({ ...run, steps: bare }).get("each")?.agentRun).toBeNull();
  });
});
