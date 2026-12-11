import { describe, expect, it } from "vitest";
import type { Port, WorkflowDef } from "../api/workflows";
import {
  AGENT_RUN_ROW,
  CANVAS_TOP,
  canvasBounds,
  canvasHeight,
  cardHeight,
  columnLayout,
  compactHeight,
  elkLayout,
  nodeHeights,
  type Positions,
} from "./layout";

const ports = (n: number, prefix: string): Port[] =>
  Array.from({ length: n }, (_, i) => ({ name: `${prefix}${i + 1}`, type: "string" }));

/** A step with 8 ports (4 in, 4 out), stacked below another step. */
const TALL: WorkflowDef = {
  id: "tall",
  name: "Tall",
  inputs: [{ name: "a", type: "string" }],
  steps: [
    { id: "first", kind: "code", inputs: ports(1, "i"), outputs: ports(1, "o") },
    { id: "eight", kind: "code", inputs: ports(4, "i"), outputs: ports(4, "o") },
  ],
  outputs: [],
};

const POSITIONS = {
  inputs: { x: 0, y: 0 },
  first: { x: 250, y: 0 },
  eight: { x: 250, y: 300 },
  outputs: { x: 500, y: 0 },
};

describe("canvas bounds", () => {
  it("measures each card compact, and the expanded card from its port count", () => {
    const heights = nodeHeights(TALL);
    expect(heights.eight).toBe(compactHeight());
    expect(heights.inputs).toBe(compactHeight(true));
    expect(compactHeight()).toBeLessThan(cardHeight(2));
    const expanded = nodeHeights(TALL, {}, "eight");
    expect(expanded.eight).toBe(cardHeight(8));
    expect(expanded.first).toBe(compactHeight());
    expect(nodeHeights(TALL, {}, "inputs").inputs).toBe(cardHeight(1, true));
  });

  it("a step with 8 ports, expanded, fits inside the canvas", () => {
    const bounds = canvasBounds(POSITIONS, nodeHeights(TALL, {}, "eight"));
    const bottom = POSITIONS.eight.y + cardHeight(8);
    expect(bounds.maxY).toBeGreaterThanOrEqual(bottom);
    // In canvas pixels: the card's bottom edge sits above the canvas's bottom (and the + below it).
    const height = canvasHeight(bounds);
    expect(CANVAS_TOP + bottom - bounds.minY).toBeLessThanOrEqual(height - 72);
  });

  it("a measured card taller than its estimate wins", () => {
    const bounds = canvasBounds(POSITIONS, nodeHeights(TALL, { eight: 900 }));
    expect(bounds.maxY).toBe(300 + 900);
  });

  it("an empty graph still has the board's minimum height", () => {
    expect(canvasHeight(canvasBounds({}, {}))).toBe(570);
  });
});

/**
 * `in` and `out` each get a column of their own: a step that reads nothing from `in` must not
 * share its column, and the last step must not share `out`'s (operator, PR #33).
 */
const ENDS: WorkflowDef = {
  id: "ends",
  name: "Ends",
  inputs: [{ name: "a", type: "string" }],
  steps: [
    { id: "reads-in", kind: "code", inputs: ports(1, "i"), outputs: ports(1, "o") },
    { id: "standalone", kind: "code", inputs: [], outputs: ports(1, "o") },
    { id: "last", kind: "code", inputs: ports(1, "i"), outputs: ports(1, "o") },
  ],
  edges: [
    { source: "inputs", source_port: "a", target: "reads-in", target_port: "i1" },
    { source: "reads-in", source_port: "o1", target: "last", target_port: "i1" },
  ],
  outputs: [
    { name: "x", type: "string", source: "steps.last.outputs.o1" },
    { name: "y", type: "string", source: "steps.reads-in.outputs.o1" },
  ],
};

function expectEndsApart(pos: Positions) {
  const steps = ["reads-in", "standalone", "last"].map((id) => pos[id].x);
  expect(pos.inputs.x).toBeLessThan(Math.min(...steps));
  expect(pos.outputs.x).toBeGreaterThan(Math.max(...steps));
}

describe("in and out columns", () => {
  it("elk puts in alone in the first column and out alone in the last", async () => {
    expectEndsApart(await elkLayout(ENDS));
  });
  it("the column fallback does the same", () => {
    expectEndsApart(columnLayout(ENDS));
  });
});

/** Two steps in one column (both read the workflow's input), each waiting on an agent run. */
const STACKED: WorkflowDef = {
  id: "stacked",
  name: "Stacked",
  inputs: [{ name: "a", type: "string" }],
  steps: [
    { id: "upper", kind: "actor_task", inputs: ports(1, "i") },
    { id: "lower", kind: "actor_task", inputs: ports(1, "i") },
  ],
  edges: [
    { source: "inputs", source_port: "a", target: "upper", target_port: "i1" },
    { source: "inputs", source_port: "a", target: "lower", target_port: "i1" },
  ],
  outputs: [],
};

/** The agent run line's own CSS (workflows.css `.wf-card__agent`), in px. */
const LINE = { margin: 4, label: 18, gap: 2, idLine: 16, stateLine: 18 };
/** The card's 190px less its 14px side margins; a 12px monospace glyph is at most 7.2px wide. */
const ID_CHARS_PER_LINE = Math.floor((190 - 2 * 14) / 7.2);

describe("room for a culture-agents run line", () => {
  it("holds a 50-character run id wrapped, and a state over two lines", () => {
    const idLines = Math.ceil(50 / ID_CHARS_PER_LINE);
    expect(idLines).toBeLessThanOrEqual(4);
    const tallest = LINE.margin + LINE.label + LINE.gap + 4 * LINE.idLine + LINE.gap + 2 * LINE.stateLine;
    expect(AGENT_RUN_ROW).toBeGreaterThanOrEqual(tallest);
    expect(compactHeight(false, true) - compactHeight()).toBe(AGENT_RUN_ROW);
    expect(cardHeight(2, false, true) - cardHeight(2)).toBe(AGENT_RUN_ROW);
    expect(compactHeight(true, true)).toBe(compactHeight(true)); // io cards never show one
  });

  it("only the cards that show one are taller", () => {
    const heights = nodeHeights(STACKED, {}, null, new Set(["upper"]));
    expect(heights.upper).toBe(compactHeight(false, true));
    expect(heights.lower).toBe(compactHeight());
  });

  const overlap = (positions: Positions, heights: Record<string, number>) => {
    const [a, b] = [positions.upper, positions.lower].sort((p, q) => p.y - q.y);
    const top = a === positions.upper ? "upper" : "lower";
    return a.x === b.x && a.y + heights[top] > b.y;
  };

  it("the column layout stacks a card with an agent run line clear of the next", () => {
    const runs = new Set(["upper", "lower"]);
    const positions = columnLayout(STACKED, runs);
    expect(positions.upper.x).toBe(positions.lower.x);
    expect(overlap(positions, nodeHeights(STACKED, {}, null, runs))).toBe(false);
  });

  it("elk stacks a card with an agent run line clear of the next", async () => {
    const runs = new Set(["upper", "lower"]);
    const positions = await elkLayout(STACKED, runs);
    expect(overlap(positions, nodeHeights(STACKED, {}, null, runs))).toBe(false);
  });
});
