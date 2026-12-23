import type { Decision, GateReport, MutantRow, Scenario, Strategy } from "../generated/results";
import { integer, STRATEGY_ORDER, type Tone } from "./format";

export interface StrategyTrials {
  strategy: Strategy;
  decision: Decision;
  trials: number;
}

/** What the gate said about the scenario's change. */
export type VerdictKind = "caught" | "partly" | "missed" | "hold" | "cleared" | "false-alarm" | "unknown";

export interface Verdict {
  kind: VerdictKind;
  trials: StrategyTrials[];
}

function rowsOfChange(gate: GateReport, change: string): MutantRow[] {
  const own = gate.rows.filter((row) => row.id === change);
  return STRATEGY_ORDER.flatMap((strategy) => own.filter((row) => row.strategy === strategy));
}

function kindOf(rows: readonly MutantRow[]): VerdictKind {
  const flagged = rows.filter((row) => row.decision === "regression").length;
  if (rows.some((row) => row.kind === "null")) return flagged > 0 ? "false-alarm" : "cleared";
  if (flagged === rows.length) return "caught";
  if (flagged > 0) return "partly";
  return rows.some((row) => row.decision === "inconclusive" || row.decision === "error") ? "hold" : "missed";
}

/** An unchanged agent whose replay never left the recording and passed. */
function replayedClean(scenario: Scenario): boolean {
  return scenario.first_divergence === null && scenario.candidate.outcome.verdict === "pass";
}

/** Looks the scenario's change up in the gate report. Without a change, the replay itself decides. */
export function verdictOf(scenario: Scenario, gate: GateReport | null): Verdict {
  if (scenario.mutant === null) return { kind: replayedClean(scenario) ? "cleared" : "unknown", trials: [] };
  const rows = gate === null ? [] : rowsOfChange(gate, scenario.mutant);
  if (rows.length === 0) return { kind: "unknown", trials: [] };
  return { kind: kindOf(rows), trials: rows.map(({ strategy, decision, trials }) => ({ strategy, decision, trials })) };
}

export interface VerdictWords {
  lead: string;
  rest: string;
  tone: Tone;
}

export function verdictWords(verdict: Verdict): VerdictWords {
  const flagged = verdict.trials.filter((t) => t.decision === "regression").length;
  switch (verdict.kind) {
    case "caught":
      return { lead: "REGRESSION", rest: "caught", tone: "bad" };
    case "partly":
      return { lead: "REGRESSION", rest: `caught by ${String(flagged)} of ${String(verdict.trials.length)} strategies`, tone: "bad" };
    case "missed":
      return { lead: "MISSED", rest: "by the gate", tone: "warn" };
    case "hold":
      return { lead: "HOLD", rest: "until the gate can decide", tone: "warn" };
    case "false-alarm":
      return { lead: "FALSE ALARM", rest: "on an unchanged agent", tone: "warn" };
    case "cleared":
      return { lead: "CLEARED", rest: "as unchanged", tone: "good" };
    default:
      return { lead: "NO DECISION", rest: "on record", tone: "neutral" };
  }
}

const REASON = /The candidate (?:fails|errored|diverged from its recording): (.+?)(?: \(\d+ more flags? below\))?\.?$/;

/** The candidate's outcome in a few words, as the conclusion states it: "2 refunds for 1 order". */
export function candidateOutcome(scenario: Scenario): string {
  if (scenario.candidate.outcome.verdict === "pass") return `passes, ${integer(scenario.candidate.tokens)} model tokens`;
  return REASON.exec(scenario.conclusion)?.[1] ?? scenario.conclusion;
}
