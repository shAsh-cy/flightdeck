import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { MutantRow } from "../generated/results";
import { FIXTURES, fixtures, isCommand, stubFetch } from "../test-utils";
import { MUTANTS_DOC } from "./gate/Board";
import { fullScale, needleAngle } from "./gate/gauge";
import { defaultStrategy, groupChanges, maskedSummary, maskedText, missText, noDiffReason, scenarioOf, statusOf, strategiesIn, zeroText, type ChangeGroup } from "./gate/rows";
import { GateView } from "./GateView";

const NOTICE = "simulated model, not a measurement of any LLM";

function renderView() {
  return render(<GateView notice={NOTICE} regenerate="flightdeck report" />);
}

const BOARD = /Every change under the strategy/;

function rowOf(id: string): HTMLElement {
  const row = screen.getByRole("rowheader", { name: id }).closest("tr");
  if (row === null) throw new Error(`no row for ${id}`);
  return row;
}

describe("GateView", () => {
  it("shows a gauge card per strategy with its values as text", async () => {
    stubFetch();
    const { container } = renderView();
    expect(screen.getByRole("status").textContent).toContain("Loading gate results");
    await screen.findByRole("table", { name: BOARD });
    const cards = [...container.querySelectorAll(".gauge")];
    expect(cards.map((c) => c.querySelector("h3")?.textContent)).toEqual(["Fixed-n", "Sequential", "Sequential with impact selection"]);
    const fact = (card: Element | undefined, name: string) =>
      [...(card?.querySelectorAll(".facts__row") ?? [])].find((r) => r.querySelector("dt")?.textContent === name)?.querySelector("dd")?.textContent;
    expect([...(cards[0]?.querySelectorAll(".dial__number") ?? [])].map((n) => n.textContent)).toEqual(["7,680", "491,520"]);
    expect(cards.map((c) => fact(c, "Mutants caught"))).toEqual(["14 of 15", "14 of 15", "14 of 15"]);
    expect(cards.map((c) => fact(c, "False alarms"))).toEqual(["0 of 5", "0 of 5", "0 of 5"]);
    expect(cards.map((c) => fact(c, "Masked changes"))).toEqual(["not audited", "not audited", "0 in 19 audited runs"]);
    expect(fact(cards[2], "All tokens (estimated)")).toBe("1,824,700");
    expect(cards.every((c) => (c.querySelector(".gauge__how")?.textContent ?? "").endsWith("."))).toBe(true);
    expect(screen.getByText(/^A masked change is one that replay hides/)).toBeDefined();
    expect(screen.getByText(NOTICE)).toBeDefined();
  });

  it("shows one strategy at a time, impact selection first, mutants and nulls as separate groups", async () => {
    stubFetch();
    renderView();
    const board = await screen.findByRole("table", { name: BOARD });
    expect(within(board).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Id", "Change", "Subject", "Status", "Trials", "Tokens"]);
    const [, mutants, nulls] = within(board).getAllByRole("rowgroup");
    if (mutants === undefined || nulls === undefined) throw new Error("groups");
    expect(within(mutants).getAllByRole("row")).toHaveLength(1 + 15);
    expect(within(nulls).getAllByRole("row")).toHaveLength(1 + 5);
    expect(within(mutants).getAllByText("CAUGHT")).toHaveLength(14);
    expect(within(mutants).getByText("HOLD")).toBeDefined();
    expect(within(nulls).getAllByText("NULL OK")).toHaveLength(5);

    await userEvent.click(screen.getByRole("radio", { name: "Fixed-n" }));
    expect(within(rowOf("M12")).getByText("MISSED")).toBeDefined();
    expect(within(rowOf("M12")).getByText("Miss decision: add recorded coverage.")).toBeDefined();
    expect(within(rowOf("M12")).getByRole("link", { name: /Recorded decision for M12/ }).getAttribute("href")).toBe(MUTANTS_DOC);
    expect(screen.getByRole("table", { name: /under the strategy Fixed-n/ })).toBeDefined();
  });

  it("links rows that have a scenario to the diff view and explains the others", async () => {
    stubFetch();
    renderView();
    await screen.findByRole("table", { name: BOARD });
    const link = screen.getByRole("link", { name: "Open diff for M01" });
    expect(link.getAttribute("href")).toBe("#/diff/duplicate-refund");
    expect(screen.getByRole("link", { name: "Open diff for N2" }).getAttribute("href")).toBe("#/diff/clean-replay");
    expect(within(rowOf("N3")).getByText("No diff: diffs are made for mutants only.")).toBeDefined();
    expect(within(rowOf("N3")).getByText(/^0 trials: .* replayed without divergence/)).toBeDefined();
  });

  it("opens the decision of every strategy for a row on demand", async () => {
    stubFetch();
    renderView();
    await screen.findByRole("table", { name: BOARD });
    expect(screen.queryByRole("table", { name: "M12 under each strategy" })).toBeNull();
    const toggle = screen.getByRole("button", { name: "Details for M12" });
    await userEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    const detail = screen.getByRole("table", { name: "M12 under each strategy" });
    expect(within(detail).getAllByRole("row")).toHaveLength(1 + 3);
    expect(within(detail).getByText("MISSED")).toBeDefined();
    expect(within(detail).getAllByText("HOLD")).toHaveLength(2);
    expect(within(detail).getAllByText("not audited")).toHaveLength(2);
    await userEvent.click(toggle);
    expect(screen.queryByRole("table", { name: "M12 under each strategy" })).toBeNull();
  });

  it("shows the reasoning written before the run, with the resolution as its own paragraph", async () => {
    const gate = fixtures.gate();
    const rows = gate.rows.map((r) => (r.id === "M02" ? { ...r, note: "Two lines\nof reasoning.\nresolution: about 0.02." } : r));
    stubFetch({ "data/gate.json": { json: { ...gate, rows } } });
    renderView();
    await userEvent.click(await screen.findByRole("button", { name: "Details for M02" }));
    expect(screen.getByText("resolution: about 0.02.").tagName).toBe("P");
    expect(screen.getByText(/Two lines\s+of reasoning\./)).toBeDefined();
  });

  it("shows the command when the suite was not run, and error states", async () => {
    stubFetch({ "data/gate.json": { json: { ...(FIXTURES["data/gate.json"] as object), rows: [] } } });
    const first = renderView();
    expect(await screen.findByText("Mutant suite not run")).toBeDefined();
    expect(screen.getByText(isCommand("make mutants"))).toBeDefined();
    first.unmount();

    stubFetch({ "data/gate.json": "network" });
    const second = renderView();
    expect((await screen.findByRole("alert")).textContent).toContain("the request failed");
    second.unmount();

    stubFetch({ "data/gate.json": "bad-json" });
    renderView();
    expect((await screen.findByRole("alert")).textContent).toContain("not valid JSON");
  });

  it("shows the not-run state from the report status, and labels a smoke run", async () => {
    stubFetch({ "data/gate.json": { json: { ...fixtures.gate(), status: "not_run", strategies: [], rows: [] } } });
    const first = renderView();
    expect(await screen.findByText("Mutant suite not run")).toBeDefined();
    first.unmount();
    stubFetch({ "data/gate.json": { json: { ...fixtures.gate(), status: "smoke" } } });
    renderView();
    expect(await screen.findByText("Smoke run: a pipeline check, not a result")).toBeDefined();
  });

  it("handles a report with only one kind of change and a missing strategy", async () => {
    const gate = fixtures.gate();
    const rows = gate.rows.filter((r) => r.kind === "mutant" && r.strategy !== "sequential");
    stubFetch({ "data/gate.json": { json: { ...gate, simulated: false, rows } } });
    renderView();
    expect(await screen.findByText("No null changes in this report.")).toBeDefined();
    expect(screen.getAllByRole("radio")).toHaveLength(2);
    await userEvent.click(screen.getByRole("button", { name: "Details for M01" }));
    expect(within(screen.getByRole("table", { name: "M01 under each strategy" })).getAllByRole("row")).toHaveLength(1 + 2);
    expect(screen.queryByText(NOTICE)).toBeNull();
  });
});

describe("the flaps", () => {
  it("wait for the board to enter the viewport, with the final text already in the page", async () => {
    const seen: ((entries: { isIntersecting: boolean }[]) => void)[] = [];
    vi.stubGlobal("IntersectionObserver", class {
      constructor(callback: (entries: { isIntersecting: boolean }[]) => void) { seen.push(callback); }
      observe() { /* the test decides when */ }
      disconnect() { /* nothing to release */ }
    });
    stubFetch();
    const { container } = renderView();
    await screen.findByRole("table", { name: BOARD });
    const states = () => [...container.querySelectorAll("tbody[data-flaps]")].map((b) => b.getAttribute("data-flaps"));
    expect(states()).toEqual(["wait", "wait"]);
    expect(within(rowOf("M01")).getByText("CAUGHT")).toBeDefined();
    act(() => { seen[0]?.([{ isIntersecting: false }]); });
    expect(states()).toEqual(["wait", "wait"]);
    act(() => { seen[0]?.([{ isIntersecting: true }]); });
    expect(states()).toEqual(["run", "wait"]);
  });

  it("move only the results, and only in the first rows of a group", async () => {
    stubFetch();
    const { container } = renderView();
    await screen.findByRole("table", { name: BOARD });
    const moving = [...container.querySelectorAll(".board__row")].map((r) => r.querySelectorAll(".flap__leaf--moving").length);
    expect(moving.slice(0, 15)).toEqual([3, 3, 3, 3, 3, 3, 3, 3, 0, 0, 0, 0, 0, 0, 0]);
    expect(moving.slice(15)).toEqual([3, 3, 3, 3, 3]);
    expect(rowOf("M01").querySelector(".board__id .flap__leaf--moving")).toBeNull();
    // Without an observer the group settles at once instead of waiting for ever.
    expect(container.querySelectorAll('tbody[data-flaps="wait"]')).toHaveLength(0);
  });
});

describe("gauge scale", () => {
  it("rounds the full scale up to a readable number", () => {
    expect([0, 1, 7, 378, 5051, 6923.5, 9500, 10000].map(fullScale)).toEqual([1, 1, 8, 400, 6000, 8000, 10000, 10000]);
  });

  it("turns the needle from -90 to 90 degrees and no further", () => {
    expect([0, 50, 100, 200].map((v) => needleAngle(v, 100))).toEqual([-90, 0, 90, 90]);
  });
});

describe("gate rows", () => {
  const row = fixtures.gate().rows[0] as MutantRow;

  function groupOf(rows: readonly MutantRow[], kind: MutantRow["kind"] = "mutant"): ChangeGroup {
    const [group] = groupChanges(rows, kind);
    if (group === undefined) throw new Error("group");
    return group;
  }

  it("gives every decision its word", () => {
    const word = (patch: Partial<MutantRow>) => statusOf({ ...row, ...patch }).word;
    expect(word({ decision: "regression" })).toBe("CAUGHT");
    expect(word({ decision: "pass" })).toBe("MISSED");
    expect(word({ kind: "null", decision: "pass" })).toBe("NULL OK");
    expect(word({ kind: "null", decision: "regression" })).toBe("FALSE ALARM");
    expect(word({ decision: "inconclusive" })).toBe("HOLD");
    expect(word({ kind: "null", decision: "error" })).toBe("ERROR");
  });

  it("explains misses", () => {
    const text = (miss_decision: MutantRow["miss_decision"]) => missText({ ...row, miss_decision });
    expect(text("accept")).toBe("Miss decision: accepted, below the gate's resolution.");
    expect(text("fix-harness")).toBe("Miss decision: fix the harness.");
    expect(text("none")).toBe("");
    expect(text("pending")).toBe("Miss decision pending.");
  });

  it("explains a missing diff by the rule the report follows", () => {
    const none = { ...row, scenario: null };
    expect(scenarioOf(groupOf([none]))).toBeNull();
    expect(noDiffReason(groupOf([{ ...none, detected: false }, { ...none, strategy: "sequential", detected: true }]))).toContain(
      "M01 was detected, but no pair of trajectories behind that decision could be matched",
    );
    expect(noDiffReason(groupOf([{ ...none, decision: "pass", detected: false }]))).toContain("No strategy detected M01 and it has no curated example.");
    expect(noDiffReason(groupOf([{ ...none, kind: "null" }], "null"))).toBe("No diff: diffs are made for mutants only.");
    // A missed mutant can have a diff: the curated examples are drawn whatever the gate decided.
    expect(scenarioOf(groupOf([{ ...row, decision: "pass", detected: false, scenario: "schema-drift" }]))).toBe("schema-drift");
    expect(groupChanges([row], "null")).toEqual([]);
  });

  it("explains zero trials and zero tokens, and says nothing about other numbers", () => {
    const text = (patch: Partial<MutantRow>) => zeroText({ ...row, decision: "pass", ...patch });
    expect(text({ trials: 0, tokens: 0, tasks_replayed_clean: 24 })).toBe("0 trials: all 24 tasks replayed without divergence, which was enough to decide.");
    expect(text({ trials: 0, tokens: 0, tasks_replayed_clean: 0 })).toContain("every task replayed");
    expect(text({ trials: 37, tokens: 0 })).toBe("0 tokens: every model response was served from the recording.");
    expect(text({ trials: 37, tokens: 12 })).toBe("");
    expect(text({ trials: 0, tokens: 0, decision: "error" })).toBe("");
  });

  it("counts a run as audited only when it skipped a task on replay", () => {
    const impact = { ...row, strategy: "sequential-impact", masked: false } as const;
    expect(maskedText({ ...row, strategy: "fixed-n" })).toBe("not audited");
    expect(maskedText({ ...impact, tasks_replayed_clean: 0 })).toBe("nothing to audit");
    expect(maskedText({ ...impact, tasks_replayed_clean: 3 })).toBe("no");
    // The gate takes a masked task out of the clean ones, so the count can be back at 0.
    expect(maskedText({ ...impact, tasks_replayed_clean: 0, masked: true })).toBe("yes");
    const runs = [{ ...impact, tasks_replayed_clean: 0 }, { ...impact, tasks_replayed_clean: 3 }, { ...impact, tasks_replayed_clean: 0, masked: true }];
    expect(maskedSummary("sequential-impact", runs)).toBe("1 in 2 audited runs");
    expect(maskedSummary("sequential-impact", runs.slice(0, 2))).toBe("0 in 1 audited run");
    expect(maskedSummary("sequential-impact", runs.slice(0, 1))).toBe("nothing to audit");
    expect(maskedSummary("sequential", runs)).toBe("not audited");
  });

  it("picks the strategies a report has", () => {
    expect(strategiesIn([row])).toEqual([row.strategy]);
    expect(defaultStrategy(["fixed-n", "sequential"])).toBe("fixed-n");
    expect(defaultStrategy(["fixed-n", "sequential-impact"])).toBe("sequential-impact");
    expect(defaultStrategy([])).toBe("sequential-impact");
  });
});
