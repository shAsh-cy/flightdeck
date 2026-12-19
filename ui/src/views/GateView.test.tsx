import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { MutantRow } from "../generated/results";
import { FIXTURES, fixtures, stubFetch } from "../test-utils";
import { decisionText, groupChanges, missText, scenarioOf } from "./gate/rows";
import { GateView } from "./GateView";

const NOTICE = "simulated model, not a measurement of any LLM";

function renderView() {
  return render(<GateView notice={NOTICE} regenerate="flightdeck report" />);
}

describe("GateView", () => {
  it("shows the strategy comparison, mutants and null changes separately", async () => {
    stubFetch();
    renderView();
    expect(screen.getByRole("status").textContent).toContain("Loading gate results");
    const strategies = await screen.findByRole("table", { name: "Strategy comparison over every change" });
    expect(within(strategies).getAllByRole("row")).toHaveLength(4);
    expect(within(strategies).getByText("Tokens (estimated, simulated model)")).toBeDefined();
    const mutants = screen.getByRole("table", { name: /Mutants, decision/ });
    const nulls = screen.getByRole("table", { name: /Null changes, decision/ });
    expect(within(mutants).getAllByRole("row")).toHaveLength(2 + 15);
    expect(within(nulls).getAllByRole("row")).toHaveLength(2 + 5);
    expect(within(mutants).getByText("Pass, missed")).toBeDefined();
    expect(within(mutants).getAllByText("Inconclusive")).toHaveLength(2);
    expect(within(mutants).getByText(/Decision: add recorded coverage/)).toBeDefined();
    expect(screen.getByText(NOTICE)).toBeDefined();
  });

  it("links rows that have a scenario to the diff view", async () => {
    stubFetch();
    renderView();
    await screen.findByRole("table", { name: /Mutants, decision/ });
    const link = screen.getByRole("link", { name: "Open diff for M01" });
    expect(link.getAttribute("href")).toBe("#/diff/duplicate-refund");
    expect(screen.getByRole("link", { name: "Open diff for N2" }).getAttribute("href")).toBe("#/diff/clean-replay");
  });

  it("shows the command when the suite was not run, and error states", async () => {
    stubFetch({ "data/gate.json": { json: { ...(FIXTURES["data/gate.json"] as object), rows: [] } } });
    const first = renderView();
    expect(await screen.findByText("Mutant suite not run")).toBeDefined();
    expect(screen.getByText("make mutants")).toBeDefined();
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
    expect(screen.getAllByText("not run").length).toBeGreaterThan(0);
    expect(screen.queryByText(NOTICE)).toBeNull();
  });
});

describe("gate rows", () => {
  const row = fixtures.gate().rows[0] as MutantRow;

  it("describes decisions for mutants and nulls", () => {
    expect(decisionText({ ...row, decision: "regression" }).text).toBe("Regression, detected");
    expect(decisionText({ ...row, decision: "pass" }).tone).toBe("bad");
    expect(decisionText({ ...row, kind: "null", decision: "regression" }).text).toBe("Regression, false alarm");
    expect(decisionText({ ...row, kind: "null", decision: "pass" }).text).toBe("Pass");
    expect(decisionText({ ...row, decision: "error" }).text).toBe("Error");
  });

  it("explains misses and finds scenarios", () => {
    expect(missText({ ...row, miss_decision: "accept", note: "" })).toBe("Decision: accepted.");
    expect(missText({ ...row, miss_decision: "fix-harness", note: "Soon." })).toBe("Decision: fix the harness. Soon.");
    expect(missText({ ...row, miss_decision: "none", note: "" })).toBe("");
    expect(missText({ ...row, miss_decision: "pending", note: "" })).toBe("Decision pending.");
    const [group] = groupChanges([{ ...row, scenario: null }], "mutant");
    if (group === undefined) throw new Error("group");
    expect(scenarioOf(group)).toBeNull();
    expect(groupChanges([row], "null")).toEqual([]);
  });
});
