/**
 * Left-to-right layered layout of a workflow graph with elkjs: Inputs in the
 * first layer, Outputs in the last, each step one layer after its latest
 * upstream — the 'Chosen — Workflows' board's columns (190px cards, 60px
 * between layers). Positions are top-left corners in flow coordinates.
 *
 * Cards are laid out at their compact height (no port rows): the Detailed
 * view expands only the selected card, which then grows downward in place,
 * raised over its neighbours, rather than reflowing the whole graph.
 *
 * elkjs is ~1.4 MB, so it is loaded on first use (its own chunk); until it
 * answers, and if it ever fails, a deterministic column layout stands in.
 */
import type { ELK as ElkApi } from "elkjs/lib/elk-api";
import type { WorkflowDef } from "../api/workflows";
import { INPUTS_NODE, OUTPUTS_NODE, parseOutputSource } from "./model";

export const CARD_WIDTH = 190;
const HEADER = 40;
const TITLE = 28;
const PORT_ROW = 30;
const PORT_PAD = 18;
/** Room for a run overlay's "succeeded on spark" line, so a run never makes cards touch. */
const RUN_ROW = 30;
/**
 * Room for a culture-agents run line (nodes.tsx `AgentRunLine`, workflows.css `.wf-card__agent`):
 * a 4px margin, the 18px label, a 50-character run id wrapped over at most four 16px lines of
 * 12px monospace in the card's 162px, and the state over at most two 18px lines (2px gaps):
 * 4 + 18 + 2 + 64 + 2 + 36 = 126, rounded up.
 */
export const AGENT_RUN_ROW = 130;
const NONE: ReadonlySet<string> = new Set();

export type Positions = Record<string, { x: number; y: number }>;

/** An expanded card's height on the board: header, title, one 30px row per port (and an agent run line). */
export function cardHeight(ports: number, io = false, agentRun = false): number {
  if (io) return HEADER + 24 + PORT_ROW * ports;
  return HEADER + TITLE + PORT_PAD + PORT_ROW * ports + RUN_ROW + (agentRun ? AGENT_RUN_ROW : 0);
}

/**
 * A compact card's height: header and title (a step, room for a run line too, and for an agent
 * run line when it shows one), or the io count line.
 */
export function compactHeight(io = false, agentRun = false): number {
  if (io) return HEADER + 24 + PORT_ROW;
  return HEADER + TITLE + PORT_PAD + RUN_ROW + (agentRun ? AGENT_RUN_ROW : 0);
}

/** A node's port count (both sides), by id. */
function portCount(wf: WorkflowDef, id: string): { ports: number; io: boolean } {
  if (id === INPUTS_NODE) return { ports: (wf.inputs ?? []).length, io: true };
  if (id === OUTPUTS_NODE) return { ports: (wf.outputs ?? []).length, io: true };
  const step = (wf.steps ?? []).find((s) => s.id === id);
  return { ports: (step?.inputs ?? []).length + (step?.outputs ?? []).length, io: false };
}

/**
 * Each node's height on the board: compact, or — for the `expanded` node — from its
 * port count; or its measured height, if taller. `agentRuns` are the steps whose card shows
 * a culture-agents run line.
 */
export function nodeHeights(
  wf: WorkflowDef,
  measured: Readonly<Record<string, number>> = {},
  expanded: string | null = null,
  agentRuns: ReadonlySet<string> = NONE,
): Record<string, number> {
  const out: Record<string, number> = {};
  for (const n of graphOf(wf, agentRuns).nodes) {
    const { ports, io } = portCount(wf, n.id);
    const estimate = n.id === expanded ? cardHeight(ports, io, agentRuns.has(n.id)) : n.height;
    out[n.id] = Math.max(estimate, measured[n.id] ?? 0);
  }
  return out;
}

/** Room above the top row for the selected step's toolbar. */
export const CANVAS_TOP = 80;
/** The board's canvas: 530 + 2 × 20 padding. */
export const CANVAS_MIN_HEIGHT = 570;
/** Room under the lowest card for the step `+` (48px, 24px off the bottom) and air. */
const CANVAS_BOTTOM = 110;

export interface Bounds {
  minX: number;
  maxX: number;
  minY: number;
  maxY: number;
}

/** The graph's extent in flow coordinates: every card's real width and height. */
export function canvasBounds(positions: Positions, heights: Readonly<Record<string, number>>): Bounds {
  const ids = Object.keys(positions);
  if (ids.length === 0) return { minX: 0, maxX: CARD_WIDTH, minY: 0, maxY: 0 };
  const xs = ids.map((id) => positions[id].x);
  const ys = ids.map((id) => positions[id].y);
  const bottoms = ids.map((id) => positions[id].y + (heights[id] ?? cardHeight(0)));
  return {
    minX: Math.min(...xs),
    maxX: Math.max(...xs) + CARD_WIDTH,
    minY: Math.min(...ys),
    maxY: Math.max(...bottoms),
  };
}

/**
 * The canvas's pixel height: toolbar room, the graph (scaled by `zoom`), room for the `+`;
 * never under the board's.
 */
export function canvasHeight(bounds: Bounds, zoom = 1): number {
  return Math.max(CANVAS_MIN_HEIGHT, CANVAS_TOP + (bounds.maxY - bounds.minY) * zoom + CANVAS_BOTTOM);
}

function graphOf(wf: WorkflowDef, agentRuns: ReadonlySet<string> = NONE) {
  const steps = wf.steps ?? [];
  const nodes = [
    { id: INPUTS_NODE, width: CARD_WIDTH, height: compactHeight(true) },
    ...steps.map((s) => ({ id: s.id, width: CARD_WIDTH, height: compactHeight(false, agentRuns.has(s.id)) })),
    { id: OUTPUTS_NODE, width: CARD_WIDTH, height: compactHeight(true) },
  ];
  const ids = new Set(nodes.map((n) => n.id));
  const pairs = new Set<string>();
  for (const e of wf.edges ?? []) pairs.add(`${e.source}\u0000${e.target}`);
  for (const o of wf.outputs ?? []) {
    const from = parseOutputSource(o.source);
    if (from) pairs.add(`${from.node}\u0000${OUTPUTS_NODE}`);
  }
  const edges = [...pairs]
    .map((p) => p.split("\u0000"))
    .filter(([s, t]) => ids.has(s) && ids.has(t) && s !== t)
    .map(([source, target], i) => ({ id: `e${i}`, sources: [source], targets: [target] }));
  return { nodes, edges };
}

/** Deterministic fallback (no elk): longest-path layers, stacked in order. */
export function columnLayout(wf: WorkflowDef, agentRuns: ReadonlySet<string> = NONE): Positions {
  const { nodes, edges } = graphOf(wf, agentRuns);
  const layer = new Map<string, number>(nodes.map((n) => [n.id, 0]));
  // One relaxation pass per node bounds the longest path.
  for (const _pass of nodes) {
    for (const e of edges) {
      const next = (layer.get(e.sources[0]) ?? 0) + 1;
      if (next > (layer.get(e.targets[0]) ?? 0)) layer.set(e.targets[0], next);
    }
  }
  // `in` alone in column 0: every step starts at column 1 at the earliest.
  for (const n of nodes) if (n.id !== INPUTS_NODE && n.id !== OUTPUTS_NODE) layer.set(n.id, Math.max(1, layer.get(n.id) ?? 0));
  // `out` alone in the column after the last step.
  const last = Math.max(1, ...[...layer.entries()].filter(([id]) => id !== OUTPUTS_NODE).map(([, l]) => l + 1));
  layer.set(OUTPUTS_NODE, Math.max(layer.get(OUTPUTS_NODE) ?? 0, last));
  const heights = new Map<number, number>();
  const out: Positions = {};
  for (const n of nodes) {
    const l = layer.get(n.id) ?? 0;
    const y = heights.get(l) ?? 0;
    out[n.id] = { x: l * (CARD_WIDTH + 60), y };
    heights.set(l, y + n.height + 40);
  }
  return out;
}

let elk: ElkApi | null = null;

export async function elkLayout(wf: WorkflowDef, agentRuns: ReadonlySet<string> = NONE): Promise<Positions> {
  const { nodes, edges } = graphOf(wf, agentRuns);
  if (!elk) {
    const { default: ELK } = await import("elkjs/lib/elk.bundled.js");
    elk = new ELK();
  }
  const result = await elk.layout({
    id: "root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": "RIGHT",
      "elk.layered.spacing.nodeNodeBetweenLayers": "60",
      "elk.spacing.nodeNode": "50",
      "elk.layered.nodePlacement.strategy": "BRANDES_KOEPF",
      // Each step as early as its inputs allow (the board's Check text sits beside Fetch text).
      "elk.layered.layering.strategy": "LONGEST_PATH_SOURCE",
      "elk.layered.crossingMinimization.semiInteractive": "true",
      // One layering for every card: a step wired to nothing would otherwise be laid out as its
      // own component, at x = 0 beside `in`.
      "elk.separateConnectedComponents": "false",
    },
    children: nodes.map((n, i) => ({
      ...n,
      layoutOptions: {
        "elk.position": `(0,${i})`,
        // `in` and `out` each own a column at either end, never shared with a step.
        ...(n.id === INPUTS_NODE ? { "elk.layered.layering.layerConstraint": "FIRST_SEPARATE" } : {}),
        ...(n.id === OUTPUTS_NODE ? { "elk.layered.layering.layerConstraint": "LAST_SEPARATE" } : {}),
      },
    })),
    edges,
  });
  const out: Positions = {};
  for (const child of result.children ?? []) out[child.id] = { x: child.x ?? 0, y: child.y ?? 0 };
  return out;
}

/** elk when it can, the column fallback when it cannot. */
export async function layoutWorkflow(wf: WorkflowDef, agentRuns: ReadonlySet<string> = NONE): Promise<Positions> {
  try {
    return await elkLayout(wf, agentRuns);
  } catch {
    return columnLayout(wf, agentRuns);
  }
}
