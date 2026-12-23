import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { GateReport } from "../generated/results";
import type { Resource } from "../lib/useResource";
import { fixtures, settle, stubFetch } from "../test-utils";
import { DiffView } from "./DiffView";
import { ScenarioDiff } from "./diff/ScenarioDiff";
import { currentRow, initialSelection, selectRow, selectWaypoint, stepSelection } from "./diff/selection";
import { waypointsOf } from "../lib/waypoints";

const NOTICE = "simulated model, not a measurement of any LLM";
const GATE: Resource<GateReport> = { status: "ready", data: fixtures.gate() };

function renderDiff(scenario: string | null = null) {
  return render(<DiffView scenario={scenario} notice={NOTICE} regenerate="flightdeck report" />);
}

function currentStep(): string {
  return screen.getByRole("button", { current: "step" }).textContent;
}

describe("DiffView", () => {
  it("opens on the first scenario with its divergence selected", async () => {
    stubFetch();
    const { container } = renderDiff();
    expect(screen.getByRole("status").textContent).toContain("Loading scenarios");
    expect(await screen.findByRole("heading", { level: 1, name: /exactly one refund/ })).toBeDefined();
    expect(screen.getByText("2 refunds for 1 order")).toBeDefined();
    expect(screen.getByText("Candidate: 2 refunds for 1 order")).toBeDefined();
    expect(await screen.findByRole("heading", { name: "REGRESSION caught" })).toBeDefined();
    expect(screen.getByText("First divergence")).toBeDefined();
    expect(container.querySelector(".row--divergence.row--selected")).not.toBeNull();
    expect(currentStep()).toContain("Step 3 is the first divergence");
    expect(screen.getByText("Step 2 of 5")).toBeDefined();
    expect(screen.getByText("Waypoint 4 of 8")).toBeDefined();
    expect(screen.getByText("Flightdeck injected: timeout after commit")).toBeDefined();
    expect(screen.getByRole("link", { name: "Duplicate refund: Duplicate refund after a timeout" }).getAttribute("aria-current")).toBe("page");
    expect(screen.getByText(/Data from a simulated model/)).toBeDefined();
  });

  it("compresses matching steps and expands them on request", async () => {
    stubFetch();
    renderDiff();
    const run = await screen.findByRole("button", { name: /3 steps match/ });
    expect(run.getAttribute("aria-expanded")).toBe("false");
    await userEvent.click(run);
    expect(run.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getAllByRole("article", { name: /step 1, model/ })).toHaveLength(2);
    await userEvent.click(run);
    expect(screen.queryAllByRole("article", { name: /step 1, model/ })).toHaveLength(0);
  });

  it("walks the narration with buttons and keys, selecting each row", async () => {
    stubFetch();
    const { container } = renderDiff();
    await screen.findByText("Step 2 of 5");
    fireEvent.keyDown(window, { key: "n" });
    expect(screen.getByText("Step 3 of 5")).toBeDefined();
    await settle();
    fireEvent.keyDown(window, { key: "ArrowRight" });
    fireEvent.keyDown(window, { key: "n" });
    expect(screen.getByText("Step 5 of 5")).toBeDefined();
    fireEvent.keyDown(window, { key: "n" });
    expect(screen.getByText("Step 5 of 5")).toBeDefined();
    expect(container.querySelector('.row--selected[data-rows~="11"]')).not.toBeNull();
    fireEvent.keyDown(window, { key: "p" });
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(screen.getByText("Step 1 of 5")).toBeDefined();
    expect(screen.getByRole("button", { name: /3 steps match/ }).getAttribute("aria-expanded")).toBe("true");
    fireEvent.keyDown(window, { key: "x" });
    fireEvent.keyDown(window, { key: "n", ctrlKey: true });
    expect(screen.getByText("Step 1 of 5")).toBeDefined();
    await userEvent.click(screen.getByRole("button", { name: /The candidate reports done/ }));
    expect(screen.getByText("Step 5 of 5")).toBeDefined();
  });

  it("selects and deselects a step by its title", async () => {
    stubFetch();
    renderDiff();
    const card = await screen.findByRole("article", { name: "Candidate step 7, send_email" });
    const toggle = within(card).getByRole("button");
    await userEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    await userEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
  });

  it("shows an identical replay compressed with its conclusion", async () => {
    stubFetch();
    renderDiff("clean-replay");
    expect(await screen.findByText(/Identical: 7 of 7 steps match/)).toBeDefined();
    expect(screen.getByRole("button", { name: /^7 steps match/ }).getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByText("First divergence")).toBeNull();
    expect(screen.getByRole("heading", { name: "CLEARED as unchanged" })).toBeDefined();
  });

  it("has empty, error, invalid and unknown-scenario states", async () => {
    stubFetch({ "data/scenarios/index.json": { json: [] } });
    const { unmount } = renderDiff();
    expect(await screen.findByText("No scenarios yet")).toBeDefined();
    unmount();

    stubFetch({ "data/scenarios/index.json": { status: 500 } });
    const second = renderDiff();
    expect((await screen.findByRole("alert")).textContent).toContain("HTTP 500");
    second.unmount();

    stubFetch({ "data/scenarios/duplicate-refund.json": { json: { id: "x" } } });
    const third = renderDiff();
    expect((await screen.findByRole("alert")).textContent).toContain("The file behind the scenario is not valid");
    third.unmount();

    stubFetch();
    renderDiff("nope");
    expect(await screen.findByText('No scenario named "nope"')).toBeDefined();
    expect(screen.getByRole("link", { name: "Open Duplicate refund after a timeout" }).getAttribute("href")).toBe("#/diff/duplicate-refund");
  });

  it("shows loading for the scenario itself", async () => {
    stubFetch({ "data/scenarios/duplicate-refund.json": "pending" });
    renderDiff();
    await waitFor(() => {
      expect(screen.getByRole("status").textContent).toContain("Loading the scenario");
    });
  });
});

describe("ScenarioDiff", () => {
  it("scrolls the selected row into view inside the lanes only", () => {
    const scrollBy = vi.fn();
    Object.defineProperty(HTMLElement.prototype, "scrollBy", { value: scrollBy, configurable: true });
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      const top = this.classList.contains("lanes") ? 0 : 900;
      return { top, bottom: top + (this.classList.contains("lanes") ? 400 : 100), left: 0, right: 0, width: 0, height: 0, x: 0, y: 0, toJSON: () => ({}) };
    });
    render(<ScenarioDiff curated scenario={fixtures.scenario()} notice={NOTICE} gate={GATE} />);
    expect(scrollBy).toHaveBeenCalledWith({ top: 616, behavior: "smooth" });
    Reflect.deleteProperty(HTMLElement.prototype, "scrollBy");
  });

  it("numbers each card within its own trajectory", () => {
    const base = fixtures.scenario();
    const alignment = [...base.alignment.slice(0, 3), { op: "match" as const, base: 3, cand: 4, differs: true }];
    render(<ScenarioDiff curated scenario={{ ...base, alignment, first_divergence: 3 }} notice={NOTICE} gate={GATE} />);
    const tape = within(screen.getByRole("region", { name: /Aligned steps/ }));
    expect(tape.getAllByText("Step 4").length).toBe(1);
    expect(tape.getAllByText("Step 5").length).toBe(1);
  });

  it("shows a send time only where the sides differ", () => {
    const base = fixtures.scenario();
    const steps = base.baseline.steps.map((step) => (step.index === 2 ? { ...step, vt_ms: 2500 } : step));
    const alignment = base.alignment.map((row, i) => (i === 2 ? { ...row, differs: true } : row));
    render(<ScenarioDiff curated scenario={{ ...base, alignment, baseline: { ...base.baseline, steps } }} notice={NOTICE} gate={GATE} />);
    expect(screen.getAllByText("Step 3").length).toBe(2);
    expect(screen.getByText("Sent at 2500 ms virtual time")).toBeDefined();
    expect(screen.getByText("Sent at 2000 ms virtual time")).toBeDefined();
    expect(screen.getByRole("button", { name: /2 steps match/ })).toBeDefined();
  });

  it("states the gate's decision on the scenario's change", () => {
    render(<ScenarioDiff curated scenario={{ ...fixtures.scenario(), gate: "Gate decision on M01: regression under fixed-n (45 trials)." }} notice={NOTICE} gate={GATE} />);
    expect(screen.getByText("Gate decision on M01: regression under fixed-n (45 trials).")).toBeDefined();
  });

  it("offers curated scenarios, and a change's own scenario only while it is open", async () => {
    const index = [
      { id: "duplicate-refund", title: "Curated one", file: "scenarios/duplicate-refund.json" },
      { id: "change-m02", title: "M02 own", file: "scenarios/change-m02.json", curated: false },
    ];
    stubFetch({ "data/scenarios/index.json": { json: index } });
    const { unmount } = render(<DiffView scenario={null} notice={NOTICE} regenerate="flightdeck report" />);
    expect(await screen.findByRole("link", { name: /Curated one/ })).toBeDefined();
    expect(screen.queryByRole("link", { name: /M02 own/ })).toBeNull();
    unmount();
    render(<DiffView scenario="change-m02" notice={NOTICE} regenerate="flightdeck report" />);
    expect(await screen.findByRole("link", { name: /M02 own/ })).toBeDefined();
  });

  it("explains a scenario without a walkthrough", () => {
    render(<ScenarioDiff curated scenario={{ ...fixtures.identical(), narration: [], mutant: null, simulated: false }} notice={NOTICE} gate={GATE} />);
    expect(screen.getByText("This scenario has no walkthrough.")).toBeDefined();
    expect(screen.queryByText(/Change /)).toBeNull();
  });
});

describe("selection", () => {
  it("starts at the divergence and clamps movement", () => {
    const s = fixtures.scenario();
    const start = initialSelection(s);
    expect(start).toEqual({ step: 1, row: 3 });
    expect(stepSelection(s, { step: 4, row: 11 }, "next")).toEqual({ step: 4, row: 11 });
    expect(stepSelection(s, { step: 0, row: 0 }, "previous")).toEqual({ step: 0, row: 0 });
    expect(selectRow(s, 6)).toEqual({ step: 3, row: 6 });
  });

  it("tells the last line before a row that has no line of its own", () => {
    const s = fixtures.scenario();
    expect(selectRow(s, 9)).toEqual({ step: 3, row: 9 });
    expect(selectRow(s, 1)).toEqual({ step: 0, row: 1 });
  });

  it("prefers the told row of a waypoint, and points at the current line without a row", () => {
    const s = fixtures.scenario();
    const waypoints = waypointsOf(s);
    const last = waypoints.find((w) => w.rows.includes(11));
    if (last === undefined) throw new Error("fixture");
    expect(last.rows).toEqual([10, 11]);
    expect(selectWaypoint(s, last)).toEqual({ step: 4, row: 11 });
    expect(currentRow(s, { step: 3, row: null })).toBe(6);
    expect(currentRow({ ...s, narration: [] }, { step: 0, row: null })).toBe(0);
  });

  it("keeps the selection when there is no narration", () => {
    const s = { ...fixtures.identical(), narration: [] };
    expect(initialSelection(s)).toEqual({ step: 0, row: null });
    expect(stepSelection(s, { step: 0, row: null }, "next")).toEqual({ step: 0, row: null });
  });

  it("opens on the line about a step only one side has, when it is told first", () => {
    const base = fixtures.scenario();
    // The candidate's extra step is on the row after the first divergence and is told before it.
    const narration = [{ row: 0, text: "Before." }, { row: 4, text: "Candidate step 4: once more." }, { row: 3, text: "Both go on." }];
    expect(initialSelection({ ...base, narration })).toEqual({ step: 1, row: 4 });
  });
});
