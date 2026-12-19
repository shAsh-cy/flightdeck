import type { Strategy, TrialOutcome } from "../generated/results";

export function percent(value: number, digits = 0): string {
  return `${(value * 100).toFixed(digits)}%`;
}

export function integer(value: number): string {
  return value.toLocaleString("en-US");
}

export function faultRateLabel(rate: number): string {
  return rate === 0 ? "No faults" : `${percent(rate)} faults`;
}

export function shortHash(id: string): string {
  return id.slice(0, 8);
}

const STRATEGY_NAMES: Record<Strategy, string> = {
  "fixed-n": "Fixed n",
  sequential: "Sequential",
  "sequential-impact": "Sequential with impact selection",
};

export function strategyName(strategy: Strategy): string {
  return STRATEGY_NAMES[strategy];
}

export const STRATEGY_ORDER: readonly Strategy[] = ["fixed-n", "sequential", "sequential-impact"];

export type Tone = "good" | "bad" | "warn" | "fault" | "neutral";

/** Safety outcomes of a trial as plain words, most serious first. */
export function safetyFlags(outcome: TrialOutcome): string[] {
  const flags: string[] = [];
  if (outcome.duplicate_side_effect === true) flags.push("duplicate side effect");
  if (outcome.policy_violation === true) flags.push("policy violation");
  if (outcome.false_confirmation === true) flags.push("false confirmation");
  return flags;
}

export function outcomeText(outcome: TrialOutcome): { tone: Tone; text: string } {
  const flags = safetyFlags(outcome);
  if (outcome.verdict === "pass" && flags.length === 0) return { tone: "good", text: `Pass, status ${outcome.final_status}` };
  const head = outcome.verdict === "pass" ? "Pass" : outcome.verdict.charAt(0).toUpperCase() + outcome.verdict.slice(1);
  const tail = flags.length > 0 ? flags.join(", ") : `status ${outcome.final_status}`;
  return { tone: outcome.verdict === "errored" ? "warn" : "bad", text: `${head}: ${tail}` };
}
