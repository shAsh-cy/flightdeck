import { describe, expect, it } from "vitest";
import type { Decision, GateReport } from "../generated/results";
import { fixtures } from "../test-utils";
import { candidateOutcome, verdictOf, verdictWords } from "./verdict";

function gateWith(decisions: Decision[], kind: "mutant" | "null" = "mutant"): GateReport {
  const gate = fixtures.gate();
  const rows = gate.rows.filter((row) => row.id === "M01").map((row, i) => ({ ...row, kind, decision: decisions[i] ?? "pass" }));
  return { ...gate, rows: rows.reverse() };
}

function words(gate: GateReport | null): string {
  const { lead, rest } = verdictWords(verdictOf(fixtures.scenario(), gate));
  return `${lead} ${rest}`;
}

describe("verdictOf", () => {
  it("reads the trials of each strategy from the gate report, in one order", () => {
    const verdict = verdictOf(fixtures.scenario(), fixtures.gate());
    expect(verdict.kind).toBe("caught");
    expect(verdict.trials.map((t) => [t.strategy, t.trials])).toEqual([["fixed-n", 384], ["sequential", 40], ["sequential-impact", 40]]);
  });

  it.each<[Decision[], string]>([
    [["regression", "regression", "regression"], "REGRESSION caught"],
    [["regression", "pass", "pass"], "REGRESSION caught by 1 of 3 strategies"],
    [["pass", "pass", "pass"], "MISSED by the gate"],
    [["pass", "inconclusive", "pass"], "HOLD until the gate can decide"],
    [["error", "pass", "pass"], "HOLD until the gate can decide"],
  ])("words %j", (decisions, expected) => {
    expect(words(gateWith(decisions))).toBe(expected);
  });

  it("clears a null change unless a strategy flagged it", () => {
    expect(words(gateWith(["pass", "pass", "pass"], "null"))).toBe("CLEARED as unchanged");
    expect(words(gateWith(["pass", "regression", "pass"], "null"))).toBe("FALSE ALARM on an unchanged agent");
  });

  it("has no decision without a report or a row", () => {
    expect(words(null)).toBe("NO DECISION on record");
    expect(words({ ...fixtures.gate(), rows: [] })).toBe("NO DECISION on record");
  });

  it("clears a replay without a change only when it is identical and passes", () => {
    const identical = { ...fixtures.identical(), mutant: null };
    expect(verdictOf(identical, null).kind).toBe("cleared");
    expect(verdictOf({ ...identical, first_divergence: 0 }, null).kind).toBe("unknown");
  });
});

describe("candidateOutcome", () => {
  const scenario = fixtures.scenario();
  it.each([
    ["The baseline passes. The candidate fails: 2 refunds for 1 order (2 more flags below).", "2 refunds for 1 order"],
    ["The baseline passes. The candidate fails: it reports failed.", "it reports failed"],
    ["The baseline passes. The candidate diverged from its recording: no such request.", "no such request"],
    ["2 refunds for 1 order", "2 refunds for 1 order"],
  ])("takes the reason from %s", (conclusion, expected) => {
    expect(candidateOutcome({ ...scenario, conclusion })).toBe(expected);
  });

  it("states what a passing replay cost", () => {
    expect(candidateOutcome(fixtures.identical())).toBe("passes, 2,410 model tokens");
  });
});
