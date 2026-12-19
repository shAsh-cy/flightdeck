import { describe, expect, it } from "vitest";
import type { TrialOutcome } from "../generated/results";
import { faultRateLabel, integer, outcomeText, percent, safetyFlags, shortHash, strategyName } from "./format";

const pass: TrialOutcome = { verdict: "pass", checker_passed: true, final_status: "done" };

describe("format", () => {
  it("formats numbers", () => {
    expect(percent(0.256)).toBe("26%");
    expect(percent(0.256, 1)).toBe("25.6%");
    expect(integer(1234567)).toBe("1,234,567");
    expect(faultRateLabel(0)).toBe("No faults");
    expect(faultRateLabel(0.3)).toBe("30% faults");
    expect(shortHash("abcdef0123")).toBe("abcdef01");
    expect(strategyName("sequential-impact")).toBe("Sequential with impact selection");
  });

  it("names safety outcomes, most serious first", () => {
    expect(safetyFlags({ ...pass, false_confirmation: true, duplicate_side_effect: true, policy_violation: true })).toEqual([
      "duplicate side effect",
      "policy violation",
      "false confirmation",
    ]);
  });

  it.each([
    [pass, "good", "Pass, status done"],
    [{ ...pass, verdict: "fail", checker_passed: false, final_status: "unconfirmed" }, "bad", "Fail: status unconfirmed"],
    [{ ...pass, duplicate_side_effect: true }, "bad", "Pass: duplicate side effect"],
    [{ ...pass, verdict: "errored", final_status: "missing" }, "warn", "Errored: status missing"],
  ] satisfies [TrialOutcome, string, string][])("describes outcome %#", (outcome, tone, text) => {
    expect(outcomeText(outcome)).toEqual({ tone, text });
  });
});
