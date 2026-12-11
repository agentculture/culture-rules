import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { mockApi } from "./fixtures/api";
import { withView } from "./fixtures/view";
import { mockWorkflowsApi } from "./fixtures/workflows";
import {
  AGENT_RUN_ID,
  LONG_AGENT_RUN_IDS,
  IMPORT_FILE_NAME,
  IMPORT_FILE_TEXT,
  SUMMARIZE_DOCUMENT_DESCRIBED,
} from "../src/workflows/fixture";

/** Where the Workflows screenshot lands, for review against the 'Chosen — Workflows' board. */
const SCREENSHOT = process.env.WORKFLOWS_SCREENSHOT ?? "test-results/workflows.png";

async function agentState(page: Page) {
  return JSON.parse((await page.locator("#agent-state").textContent()) ?? "{}");
}

async function open(page: Page, path = "/workflows?id=summarize-document") {
  // The canvas scenarios drive the Detailed (steps) view; a workflow opens in Simple by default.
  await withView(page);
  await mockApi(page);
  const calls = await mockWorkflowsApi(page);
  await page.goto(path);
  await expect.poll(async () => (await agentState(page)).status).toBe("ready");
  await expect(step(page, "Decide")).toBeVisible();
  return calls;
}

const step = (page: Page, name: string): Locator =>
  page.getByRole("group", { name, exact: true });
const edge = (page: Page, id: string) => page.getByTestId(`rf__edge-${id}`);
const dash = (locator: Locator) =>
  locator.locator(".react-flow__edge-path").evaluate((el) => getComputedStyle(el).strokeDasharray);

/**
 * Drag a wire from an expanded card's port handle onto a compact card: the card under the
 * pointer expands while the wire is dragged, then the drop lands on its `port` handle.
 */
async function dragWire(page: Page, from: Locator, onto: Locator, port: string) {
  await from.hover();
  await page.mouse.down();
  const box = (await onto.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + 20, { steps: 8 });
  const target = onto.locator(`[data-port="${port}"] .react-flow__handle`);
  await expect(target).toBeVisible();
  const handle = (await target.boundingBox())!;
  await page.mouse.move(handle.x + handle.width / 2, handle.y + handle.height / 2, { steps: 8 });
  await page.mouse.up();
}

test.describe("Workflows tab", () => {
  test("matches the 'Chosen — Workflows' board layout (screenshot)", async ({ page }) => {
    await open(page);
    // Head: Fraunces 40px title, version chip, Import / Export / repo picker / Run.
    const h1 = page.getByRole("heading", { level: 1, name: "Summarize document" });
    expect(await h1.evaluate((el) => getComputedStyle(el).fontSize)).toBe("40px");
    expect(await h1.evaluate((el) => getComputedStyle(el).fontFamily)).toContain("Fraunces");
    await expect(page.getByText("v3", { exact: true })).toBeVisible();
    for (const name of ["Import", "Export", "Run"]) {
      await expect(page.getByRole("button", { name, exact: true })).toBeVisible();
    }
    await expect(page.getByRole("button", { name: /agentculture\/workflows/ })).toBeVisible();

    // Columns left to right: in | Fetch text, Check text | Review | Decide | out.
    const x = async (name: string) => (await step(page, name).boundingBox())!.x;
    const order = ["Inputs", "Fetch text", "Review", "Decide", "Outputs"];
    const xs = await Promise.all(order.map(x));
    expect([...xs].sort((a, b) => a - b)).toEqual(xs);
    expect(Math.abs((await x("Check text")) - (await x("Fetch text")))).toBeLessThan(4);

    // Stage shapes: 190px cards; Decide (logic) dashed; in/out dashed with no shadow.
    const box = (await step(page, "Review").boundingBox())!;
    expect(Math.round(box.width)).toBe(190);
    const decide = step(page, "Decide").locator(".wf-card");
    expect(await decide.evaluate((el) => getComputedStyle(el).borderTopStyle)).toBe("dashed");
    expect(
      await step(page, "Inputs").locator(".wf-card").evaluate((el) => getComputedStyle(el).borderTopStyle),
    ).toBe("dashed");

    // Machine colors on the card headers: spark teal, thor amber, spark2 blue.
    const head = (name: string) =>
      step(page, name).locator(".wf-card__machine").evaluate((el) => getComputedStyle(el).backgroundColor);
    expect(await head("Fetch text")).toBe("rgb(227, 241, 238)");
    expect(await head("Review")).toBe("rgb(251, 234, 223)");
    expect(await head("Check text")).toBe("rgb(230, 233, 248)");

    // Type scale: step names 17px bold.
    const name = step(page, "Review").locator(".wf-card__name");
    expect(await name.evaluate((el) => getComputedStyle(el).fontSize)).toBe("17px");

    // Compact: no port rows, one edge per connected pair (8 wires, 7 pairs), labelled with
    // its wire count when it carries more than one. Dashed edges mark cross-machine hops;
    // same-machine edges are solid.
    await expect(page.locator(".wf-canvas [data-port]")).toHaveCount(0);
    await expect(page.locator(".react-flow__edge")).toHaveCount(7);
    await expect(page.getByRole("img", { name: "2 connections", exact: true })).toHaveText("2");
    expect(await dash(edge(page, "bundle:fetch-text->review"))).toBe("7px, 6px");
    expect(await dash(edge(page, "bundle:review->outputs"))).toBe("7px, 6px");
    expect(await dash(edge(page, "bundle:decide->outputs"))).toBe("none");
    expect(await dash(edge(page, "bundle:inputs->check-text"))).toBe("none");
    await expect(page.getByText("crosses machines")).toBeVisible();
    await expect(page.getByRole("button", { name: "Add step" })).toBeVisible();

    // The board shows Review selected, its toolbar floating above it.
    await step(page, "Review").locator(".wf-card__name").click();
    await expect(page.getByRole("button", { name: "on thor" })).toBeVisible();
    // Selected, Review shows its ports (14px mono) and its wires are drawn port to port.
    const port = step(page, "Review").locator('[data-port="in:diff"]');
    expect(await port.evaluate((el) => getComputedStyle(el).fontSize)).toBe("14px");
    await expect(step(page, "Review").locator("[data-port]")).toHaveCount(3);
    await expect(page.locator(".react-flow__edge")).toHaveCount(7);
    expect(await dash(edge(page, "fetch-text.diff->review.diff"))).toBe("7px, 6px");
    expect(await dash(edge(page, "review.owner->outputs.owner"))).toBe("7px, 6px");
    expect(await dash(edge(page, "bundle:decide->outputs"))).toBe("none");
    await expect(edge(page, "bundle:fetch-text->review")).toHaveCount(0);
    await page.mouse.move(0, 0);
    // The selection ring is a 3px ink outline once its transition settles.
    await expect
      .poll(() => step(page, "Review").locator(".wf-card").evaluate((el) => getComputedStyle(el).boxShadow))
      .toContain("0px 0px 0px 3px");
    await page.screenshot({ path: SCREENSHOT, fullPage: true });
  });

  test("edits a step's placement, enable switch and saves with PUT", async ({ page }) => {
    const calls = await open(page);
    await step(page, "Review").locator(".wf-card__name").click();
    await page.getByRole("button", { name: "on thor" }).click();
    const dialog = page.getByRole("dialog", { name: "Placement of Review" });
    await dialog.getByRole("radio", { name: "On a machine" }).check();
    await dialog.getByRole("combobox", { name: "Machine" }).selectOption("spark");
    await dialog.getByRole("button", { name: "Apply" }).click();
    await expect(step(page, "Review").getByRole("button", { name: "on spark" })).toBeVisible();
    // Fetch text (spark) -> Review (now spark) is no longer a hop.
    await expect.poll(() => dash(edge(page, "fetch-text.diff->review.diff"))).toBe("none");
    await expect(step(page, "Review")).toHaveAttribute("data-machine-slot", "0");

    const toggle = step(page, "Check text").getByRole("switch", { name: "Check text enabled" });
    await toggle.click();
    await expect(toggle).toHaveAttribute("aria-checked", "false");

    await page.getByRole("button", { name: "Save" }).click();
    await expect.poll(() => calls.filter((c) => c.method === "PUT").length).toBe(1);
    const put = calls.find((c) => c.method === "PUT")!;
    expect(put.path).toBe("/api/workflows/summarize-document");
    const body = put.body as { steps: { id: string; placement: unknown; enabled: boolean }[] };
    expect(body.steps.find((s) => s.id === "review")!.placement).toEqual({ machine: "spark" });
    expect(body.steps.find((s) => s.id === "check-text")!.enabled).toBe(false);
    await expect(page.getByRole("button", { name: "Save" })).toHaveCount(0);
  });

  test("typed ports: a drag between mismatched types is refused, a matching one wires", async ({ page }) => {
    await open(page);
    const handle = (name: string, port: string) =>
      step(page, name).locator(`[data-port="${port}"] .react-flow__handle`);
    // Ports show once their card is selected.
    await expect(handle("Review", "in:diff")).toHaveCount(0);
    await step(page, "Review").locator(".wf-card__name").click();
    await expect(handle("Review", "in:diff")).toHaveAttribute("data-port-type", "string");

    // boolean -> string: refused. Drag from the selected Check text onto the compact Review.
    await step(page, "Check text").locator(".wf-card__name").click();
    await expect(handle("Review", "in:diff")).toHaveCount(0);
    await dragWire(page, handle("Check text", "out:passed"), step(page, "Review"), "in:diff");
    await expect(page.getByText(/Not wired: cannot wire passed/)).toBeVisible();
    // The drop target collapses again once the drag ends.
    await expect(handle("Review", "in:diff")).toHaveCount(0);
    await step(page, "Review").locator(".wf-card__name").click();
    await expect(edge(page, "check-text.passed->review.diff")).toHaveCount(0);
    await expect(edge(page, "fetch-text.diff->review.diff")).toHaveCount(1);

    // string -> string: wires, replacing what fed Review's diff. Dragged the other way,
    // from the selected Review's input onto the compact Inputs card.
    await dragWire(page, handle("Review", "in:diff"), step(page, "Inputs"), "out:repo");
    await expect(edge(page, "inputs.repo->review.diff")).toHaveCount(1);
    await expect(edge(page, "fetch-text.diff->review.diff")).toHaveCount(0);
  });

  test("deletes a step and adds one", async ({ page }) => {
    await open(page);
    await step(page, "Check text").locator(".wf-card__name").click();
    await page.getByRole("button", { name: "Delete Check text" }).click();
    await expect(step(page, "Check text")).toHaveCount(0);
    await expect(edge(page, "check-text.passed->decide.passed")).toHaveCount(0);
    await page.getByRole("button", { name: "Add step" }).click();
    await expect(step(page, "New step")).toBeVisible();
    expect((await agentState(page)).workflows.dirty).toBe(true);
  });

  test("Import, Export and the repo picker call the io endpoints", async ({ page }) => {
    const calls = await open(page);
    expect(calls.some((c) => c.method === "GET" && c.path === "/api/repos")).toBe(true);
    await page.getByRole("button", { name: /agentculture\/workflows/ }).click();
    await page.getByRole("option", { name: "agentculture/rules-lab" }).click();
    await expect(page.getByRole("button", { name: /agentculture\/rules-lab/ })).toBeVisible();

    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: "Export", exact: true }).click();
    expect((await download).suggestedFilename()).toMatch(/\.json$/);
    expect(calls.some((c) => c.method === "GET" && c.path === "/api/export" && c.search === "?format=json")).toBe(true);

    await page.getByLabel("Import files").setInputFiles({
      name: IMPORT_FILE_NAME,
      mimeType: "application/json",
      buffer: Buffer.from(IMPORT_FILE_TEXT),
    });
    const plan = page.getByRole("dialog", { name: "Import plan" });
    await expect(plan).toContainText("workflows/triage.json");
    await plan.getByRole("button", { name: "Apply import" }).click();
    await expect(plan).toHaveCount(0);
    const imports = calls.filter((c) => c.method === "POST" && c.path === "/api/import");
    expect(imports.map((c) => (c.body as { apply: boolean }).apply)).toEqual([false, true]);

    // The picked repository: export into it (a commit) and import from it, each dry-run first.
    await page.getByRole("button", { name: /agentculture\/rules-lab/ }).click();
    await page.getByRole("button", { name: "Export to repo" }).click();
    const exportPlan = page.getByRole("dialog", { name: "Export plan" });
    await expect(exportPlan).toContainText("workflows/summarize-document.json");
    await exportPlan.getByRole("button", { name: "Apply export" }).click();
    await expect(page.getByText(/Exported 1 change to agentculture\/rules-lab \(0123456\)/)).toBeVisible();
    const toRepo = calls.filter((c) => c.method === "POST" && c.path === "/api/export").map((c) => c.body);
    expect(toRepo).toEqual([
      { repo: "agentculture/rules-lab", apply: false },
      { repo: "agentculture/rules-lab", apply: true },
    ]);

    await page.getByRole("button", { name: /agentculture\/rules-lab/ }).click();
    await page.getByRole("button", { name: "Import from repo" }).click();
    await page.getByRole("dialog", { name: "Import plan" }).getByRole("button", { name: "Apply import" }).click();
    const importCalls = () => calls.filter((c) => c.method === "POST" && c.path === "/api/import");
    await expect.poll(() => importCalls().length).toBe(4);
    const fromRepo = importCalls().slice(2);
    expect(fromRepo.map((c) => c.body)).toEqual([
      { repo: "agentculture/rules-lab", apply: false },
      { repo: "agentculture/rules-lab", apply: true },
    ]);
  });

  test("a run lights its path with each step's host and outcome (persisted run state)", async ({ page }) => {
    const calls = await open(page, "/workflows?id=summarize-document&run=run-7");
    expect(calls.some((c) => c.path === "/api/runs/run-7")).toBe(true);
    await expect(step(page, "Decide")).toHaveAttribute("data-run-status", "failed");
    await expect(step(page, "Decide")).toContainText("failed on spark");
    await expect(step(page, "Review")).toContainText("succeeded on thor");
    await expect(step(page, "Check text")).toContainText("succeeded on spark2");
    await expect(step(page, "Fetch text")).toContainText("succeeded on spark");
    // Bundles are lit when a wire in them is; selected, Review's own wires are lit port to port.
    await expect(edge(page, "bundle:review->decide")).toHaveClass(/is-lit/);
    await expect(edge(page, "bundle:decide->outputs")).not.toHaveClass(/is-lit/);
    await step(page, "Review").locator(".wf-card__name").click();
    await expect(edge(page, "review.findings->decide.findings")).toHaveClass(/is-lit/);
    await expect(edge(page, "bundle:decide->outputs")).not.toHaveClass(/is-lit/);
    const state = await agentState(page);
    expect(state.workflows.run).toEqual({ id: "run-7", status: "failed" });
    // `animations: "disabled"` fast-forwards the lit edges' transition to its end state.
    await page.screenshot({ path: SCREENSHOT.replace(/\.png$/, "-run.png"), fullPage: true, animations: "disabled" });
  });

  test("a step waiting on a culture-agents run shows its run id; one not named yet says so", async ({ page }) => {
    const calls = await open(page, "/workflows?id=summarize-document&run=run-10");
    expect(calls.some((c) => c.path === "/api/runs/run-10")).toBe(true);
    const runId = (card: Locator) => card.locator("code.wf-card__agent-id");
    const review = step(page, "Review");
    await expect(review).toContainText("waiting on thor");
    await expect(runId(review)).toHaveText(AGENT_RUN_ID);
    await expect(review.locator(".wf-card__agent-state")).toHaveText("submitted");
    // The visible label is the list's term and the id its value; nothing renames the id, so
    // the accessibility tree reads the id itself.
    await expect(review.locator("dl.wf-card__agent > dt")).toHaveText("agent run");
    await expect(review.locator("dl.wf-card__agent > dd > code")).toHaveText(AGENT_RUN_ID);
    await expect(runId(review)).not.toHaveAttribute("aria-label");
    await expect(review).toMatchAriaSnapshot(`- code: ${AGENT_RUN_ID}`);
    const decide = step(page, "Decide");
    await expect(decide.locator(".wf-card__agent")).toContainText("submitting, no run id yet");
    await expect(runId(decide)).toHaveCount(0);
    // The id is selectable whole, as text (user-select: all), to paste into `agents runs show`.
    await expect(runId(review)).toHaveCSS("user-select", "all");
    // Two cards in one column, each with a long id wrapped: the upper never covers the lower.
    const fetch = step(page, "Fetch text");
    const check = step(page, "Check text");
    await expect(runId(fetch)).toHaveText(LONG_AGENT_RUN_IDS["fetch-text"]);
    await expect(runId(check)).toHaveText(LONG_AGENT_RUN_IDS["check-text"]);
    const boxes = await Promise.all([fetch.boundingBox(), check.boundingBox()]);
    const [upper, lower] = boxes.map((b) => b ?? { x: 0, y: 0, width: 0, height: 0 }).sort((a, b) => a.y - b.y);
    expect(boxes.every((b) => b !== null)).toBe(true);
    expect(Math.abs(upper.x - lower.x)).toBeLessThan(1); // one column
    expect(upper.y + upper.height).toBeLessThanOrEqual(lower.y);
    const results = await new AxeBuilder({ page }).analyze();
    const bad = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    expect(bad.map((v) => `${v.id} — ${v.help}`)).toEqual([]);
  });

  test("keyboard: a step is reachable, Enter selects it, its toolbar is operable", async ({ page }) => {
    await open(page);
    await step(page, "Review").focus();
    await page.keyboard.press("Enter");
    const chip = page.getByRole("button", { name: "on thor" });
    await expect(chip).toBeVisible();
    await chip.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("dialog", { name: "Placement of Review" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog", { name: "Placement of Review" })).toHaveCount(0);
  });

  test("axe: no serious or critical violations, also with a run and an open editor", async ({ page }) => {
    await open(page, "/workflows?id=summarize-document&run=run-7");
    const check = async (label: string) => {
      const results = await new AxeBuilder({ page }).analyze();
      const bad = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
      expect(bad.map((v) => `${label}: ${v.id} — ${v.help} (${v.nodes.map((n) => n.target).join(" ")})`)).toEqual([]);
    };
    await check("board");
    await step(page, "Decide").locator(".wf-card__name").click();
    await page.getByRole("button", { name: "Edit Decide" }).click();
    await expect(page.getByRole("dialog", { name: "Edit Decide" })).toBeVisible();
    await check("editor");
  });

  test("zoom (d19): buttons, keys and ctrl + wheel zoom; a plain wheel scrolls the page", async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 600 }); // a page taller than the window
    await open(page);
    const zoom = page.getByRole("group", { name: "Zoom" });
    const level = page.getByTestId("zoom-level");
    const card = async () => Math.round((await step(page, "Review").boundingBox())!.width);
    await expect(level).toHaveText(/100%/);
    expect(await card()).toBe(190);
    // Large targets: every zoom button is at least 44px square.
    for (const name of ["Zoom out", "Zoom in", "Fit to width"]) {
      const box = (await zoom.getByRole("button", { name }).boundingBox())!;
      expect(Math.min(box.width, box.height)).toBeGreaterThanOrEqual(44);
    }
    await zoom.getByRole("button", { name: "Zoom out" }).click();
    await expect(level).toHaveText(/80%/);
    await expect.poll(card).toBe(152);
    // Keyboard, with focus in the canvas.
    await step(page, "Review").focus();
    await page.keyboard.press("+");
    await page.keyboard.press("+");
    await expect(level).toHaveText(/125%/);
    // 0 fits the graph to the canvas width: no more sideways scrolling.
    const scroller = page.locator(".wf-canvas__scroll");
    const overflow = () => scroller.evaluate((el) => el.scrollWidth - el.clientWidth);
    expect(await overflow()).toBeGreaterThan(0); // the board's graph is wider than the canvas
    await page.keyboard.press("0");
    await expect(level).not.toHaveText(/125%/);
    await expect.poll(overflow).toBeLessThanOrEqual(1);
    const fitted = await level.textContent();
    // A plain wheel over the canvas scrolls the page and leaves the zoom alone.
    const canvas = page.getByRole("region", { name: "Workflow canvas" });
    const box = (await canvas.boundingBox())!;
    await page.mouse.move(box.x + 30, box.y + box.height / 2);
    await page.mouse.wheel(0, 200);
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(0);
    await expect(level).toHaveText(fitted!);
    // ctrl + wheel (a trackpad pinch arrives as one) zooms. The page scrolls smoothly
    // (tokens.css): let it come to rest (two polls 100ms apart read the same scrollY),
    // then put the pointer back over the canvas.
    let lastY = Number.NaN;
    await expect
      .poll(
        async () => {
          const y = await page.evaluate(() => window.scrollY);
          const settled = y === lastY;
          lastY = y;
          return settled;
        },
        { intervals: [100] },
      )
      .toBe(true);
    const after = (await canvas.boundingBox())!;
    await page.mouse.move(after.x + 30, after.y + Math.min(after.height / 2, 80));
    await page.keyboard.down("Control");
    await page.mouse.wheel(0, 300);
    await page.keyboard.up("Control");
    await expect.poll(async () => parseInt((await level.textContent())!.replace(/\D/g, ""), 10)).toBeLessThan(parseInt(fitted!.replace(/\D/g, ""), 10));
  });

  test("phone width: the zoom row and the step + do not overlap and both take clicks (d19)", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 800 });
    await open(page);
    const zoom = page.getByRole("group", { name: "Zoom" });
    const add = page.getByRole("button", { name: "Add step" });
    // No width between a phone and the desktop board puts the + under the zoom row.
    for (const width of [1280, 1000, 860, 760, 700, 640, 560, 480, 390, 360]) {
      await page.setViewportSize({ width, height: 800 });
      await add.scrollIntoViewIfNeeded();
      const a = (await zoom.boundingBox())!;
      const b = (await add.boundingBox())!;
      const intersects =
        a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;
      expect(intersects, `at ${width}px`).toBe(false);
    }
    await page.setViewportSize({ width: 390, height: 800 });
    await add.scrollIntoViewIfNeeded();
    // Every zoom button and the + receive a click at their centre (nothing paints over them).
    for (const control of [
      zoom.getByRole("button", { name: "Zoom out" }),
      zoom.getByRole("button", { name: "Zoom in" }),
      zoom.getByRole("button", { name: "Fit to width" }),
      add,
    ]) {
      const hit = await control.evaluate((el) => {
        const r = el.getBoundingClientRect();
        const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
        return at === el || el.contains(at);
      });
      expect(hit).toBe(true);
    }
    await zoom.getByRole("button", { name: "Zoom in" }).click({ trial: true });
    await add.click({ trial: true });
  });

  test("Fit after narrowing the window fits the new width (d19)", async ({ page }) => {
    await open(page);
    const scroller = page.locator(".wf-canvas__scroll");
    const overflow = () => scroller.evaluate((el) => el.scrollWidth - el.clientWidth);
    const fit = page.getByRole("button", { name: "Fit to width" });
    await fit.click();
    await expect.poll(overflow).toBeLessThanOrEqual(1);
    const wide = await page.getByTestId("zoom-level").textContent();
    await page.setViewportSize({ width: 1000, height: 880 });
    await fit.click();
    await expect(page.getByTestId("zoom-level")).not.toHaveText(wide!);
    await expect.poll(overflow).toBeLessThanOrEqual(1);
  });

  test("(i) on the head: mouse and keyboard, the API's lines, focus return (d19)", async ({ page }) => {
    await open(page);
    const head = page.locator(".wf-head");
    const about = head.getByRole("button", { name: "About Summarize document" });
    const box = (await about.boundingBox())!;
    expect(Math.min(box.width, box.height)).toBeGreaterThanOrEqual(36); // 44px hit area via d4
    await expect(about).toHaveAttribute("aria-expanded", "false");
    await about.click();
    const panel = head.getByRole("dialog", { name: "About Summarize document" });
    await expect(panel.getByTestId("about-lines")).toHaveText(SUMMARIZE_DOCUMENT_DESCRIBED.lines.join("\n"));
    await expect(panel).toBeFocused();
    expect(await panel.getByTestId("about-lines").evaluate((el) => getComputedStyle(el).whiteSpace)).toBe("pre");
    const results = await new AxeBuilder({ page }).analyze();
    const bad = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    expect(bad.map((v) => `${v.id} — ${v.help}`)).toEqual([]);
    await page.keyboard.press("Escape");
    await expect(panel).toBeHidden();
    await expect(about).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(panel).toBeVisible();
    await page.keyboard.press("Escape");
    await page.keyboard.press(" ");
    await expect(panel).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(about).toBeFocused();
  });

  test("(i) panels stay inside the window beside a long description (d19)", async ({ page }) => {
    // A long nested document pipeline exercises panel placement and scrolling.
    const lines = [
      "1 read — read the source document from the configured content root",
      "2 extract — extract paragraphs and their source references",
      "3 sections — for each section (up to 200), preserving source order:",
      "  3.1 summarise — document-agent (agent)",
      "  3.2 validate — check required fields on spark2",
      "  3.3 format — render the summary and references as Markdown with a heading and source links",
      "  3.4 collect — keep the rendered section for the complete document",
      "4 render — assemble the sections and title into the final document",
      "5 publish — library.push as library-app",
      "6 notify — github.comment as github-app with the published item link",
    ];
    await open(page);
    // Registered last, so it wins over the fixture for every workflow's describe.
    await page.route(/\/api\/workflows\/[^/]+\/describe$/, (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ id: "summarize-document", kind: "workflow", lines, entries: [] }),
      }),
    );
    for (const width of [1280, 1000, 800]) {
      await page.setViewportSize({ width, height: 880 });
      // The head's (i) on the open workflow (the overview's chain section, with its row (i), is gone: d13).
      for (const [path, scope] of [["/workflows?id=summarize-document", page.locator(".wf-head")]] as const) {
        await page.goto(path);
        const about = scope.getByRole("button", { name: "About Summarize document" });
        await about.click();
        const panel = scope.getByRole("dialog", { name: "About Summarize document" });
        await expect(panel.getByTestId("about-lines")).toHaveText(lines.join("\n"));
        const box = (await panel.boundingBox())!;
        expect(box.x, `left at ${width}px`).toBeGreaterThanOrEqual(0);
        expect(box.x + box.width, `right at ${width}px`).toBeLessThanOrEqual(width);
        expect(
          await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
          `no page overflow at ${width}px`,
        ).toBe(true);
        const close = panel.getByRole("button", { name: "Close" });
        // Strict: hit-test Close's centre once, with no retry. (A reopened panel used to show
        // the last lines, then "Reading…", then the fresh lines, so this caught a Close that
        // had just been replaced; the panel now keeps its content while it re-reads.)
        const hit = await close.evaluate((el) => {
          el.scrollIntoView({ block: "center", behavior: "instant" as ScrollBehavior });
          const r = el.getBoundingClientRect();
          const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
          return r.right <= window.innerWidth && (at === el || el.contains(at));
        });
        expect(hit, `Close clickable at ${width}px`).toBe(true);
        await close.click();
        await expect(panel).toBeHidden();
      }
    }
  });

  test("(i) docks to the bottom of the screen at phone width (d19)", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 800 });
    await open(page);
    await page.locator(".wf-head").getByRole("button", { name: "About Summarize document" }).click();
    const panel = page.locator(".wf-head").getByRole("dialog", { name: "About Summarize document" });
    await expect(panel.getByTestId("about-lines")).toBeVisible();
    const b = (await panel.boundingBox())!;
    expect(b.x).toBeGreaterThanOrEqual(0);
    expect(b.x + b.width).toBeLessThanOrEqual(390);
  });

  test("prefers-reduced-motion disables the canvas transitions", async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await open(page);
    const card = step(page, "Review").locator(".wf-card");
    const d = await card.evaluate((el) => getComputedStyle(el).transitionDuration);
    expect(d.split(",").every((v) => parseFloat(v) <= 0.00001)).toBe(true);
    // A button zoom lands at once (no animated transition) under reduced motion (d19).
    await page.getByRole("button", { name: "Zoom in" }).click();
    const transform = await page
      .locator(".wf-canvas .react-flow__viewport")
      .evaluate((el) => (el as HTMLElement).style.transform);
    expect(transform).toContain("scale(1.25)");
  });
});
