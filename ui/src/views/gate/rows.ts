import type { MissDecision, MutantKind, MutantRow, Strategy } from "../../generated/results";
import type { IconName } from "../../components/Icon";
import { STRATEGY_ORDER } from "../../lib/format";

/** One change (mutant or null) with its row per strategy. */
export interface ChangeGroup {
  id: string;
  kind: MutantKind;
  first: MutantRow;
  byStrategy: Partial<Record<Strategy, MutantRow>>;
}

export function groupChanges(rows: readonly MutantRow[], kind: MutantKind): ChangeGroup[] {
  const groups = new Map<string, ChangeGroup>();
  for (const row of rows) {
    if (row.kind !== kind) continue;
    const group = groups.get(row.id) ?? { id: row.id, kind, first: row, byStrategy: {} };
    group.byStrategy[row.strategy] = row;
    groups.set(row.id, group);
  }
  return [...groups.values()];
}

/** The strategies this report has rows for, in display order. */
export function strategiesIn(rows: readonly MutantRow[]): Strategy[] {
  return STRATEGY_ORDER.filter((s) => rows.some((r) => r.strategy === s));
}

const PREFERRED: Strategy = "sequential-impact";

export function defaultStrategy(strategies: readonly Strategy[]): Strategy {
  return strategies.includes(PREFERRED) ? PREFERRED : (strategies[0] ?? PREFERRED);
}

export function scenarioOf(group: ChangeGroup): string | null {
  return Object.values(group.byStrategy).find((r) => r.scenario != null)?.scenario ?? null;
}

/**
 * Why a change has no diff to open. The report makes a diff for each curated example,
 * caught or not, and for each other mutant some strategy detected, when a pair of
 * recordings behind that decision is found (report/scenarios.py, report/cli_entry.py).
 */
export function noDiffReason(group: ChangeGroup): string {
  if (group.kind === "null") return "No diff: diffs are made for mutants only.";
  if (Object.values(group.byStrategy).some((r) => r.detected)) {
    return `No diff: ${group.id} was detected, but no pair of trajectories behind that decision could be matched to its two recordings (docs/STATUS.md, known issues).`;
  }
  return `No diff: one is made from the trajectories behind a detection, or for a curated example. No strategy detected ${group.id} and it has no curated example.`;
}

export type StatusId = "caught" | "missed" | "null-ok" | "false-alarm" | "hold" | "error";

export interface BoardStatus {
  id: StatusId;
  word: string;
  icon: IconName;
  meaning: string;
}

export const STATUSES: Record<StatusId, BoardStatus> = {
  caught: { id: "caught", word: "CAUGHT", icon: "check", meaning: "a mutant the gate flagged as a regression" },
  missed: { id: "missed", word: "MISSED", icon: "alert", meaning: "a mutant the gate passed" },
  "null-ok": { id: "null-ok", word: "NULL OK", icon: "circle", meaning: "a harmless change the gate passed" },
  "false-alarm": { id: "false-alarm", word: "FALSE ALARM", icon: "cross", meaning: "a harmless change the gate flagged" },
  hold: { id: "hold", word: "HOLD", icon: "clock", meaning: "inconclusive within the trial budget" },
  error: { id: "error", word: "ERROR", icon: "diamond", meaning: "the gate run failed" },
};

/** The board's word for a decision on this kind of change. */
export function statusOf(row: MutantRow): BoardStatus {
  if (row.decision === "inconclusive") return STATUSES.hold;
  if (row.decision === "error") return STATUSES.error;
  const flagged = row.decision === "regression";
  if (row.kind === "mutant") return flagged ? STATUSES.caught : STATUSES.missed;
  return flagged ? STATUSES["false-alarm"] : STATUSES["null-ok"];
}

const MISS: Record<MissDecision, string> = {
  none: "",
  "fix-harness": "Miss decision: fix the harness.",
  "add-coverage": "Miss decision: add recorded coverage.",
  accept: "Miss decision: accepted, below the gate's resolution.",
  pending: "Miss decision pending.",
};

/** The written decision for a miss under this strategy; empty when it was not a miss. */
export function missText(row: MutantRow): string {
  return MISS[row.miss_decision];
}

/** What a zero in the trials or tokens column means; empty when neither is zero. */
export function zeroText(row: MutantRow): string {
  if (row.decision === "error") return "";
  if (row.trials === 0) {
    const tasks = row.tasks_replayed_clean > 0 ? `all ${String(row.tasks_replayed_clean)} tasks` : "every task";
    return `0 trials: ${tasks} replayed without divergence, which was enough to decide.`;
  }
  return row.tokens === 0 ? "0 tokens: every model response was served from the recording." : "";
}

/** Only impact selection passes tasks on replay alone, so only it audits for masked changes. */
export function auditsMasking(strategy: Strategy): boolean {
  return strategy === "sequential-impact";
}

/** The audit runs the tasks that were skipped on replay, so a run that skipped none had nothing to audit. */
function wasAudited(row: MutantRow): boolean {
  // A masked task is no longer counted as replayed clean, so a masked run was audited whatever the count says.
  return auditsMasking(row.strategy) && (row.masked || row.tasks_replayed_clean > 0);
}

/** Whether replay hid this change, in words. */
export function maskedText(row: MutantRow): string {
  if (!auditsMasking(row.strategy)) return "not audited";
  if (!wasAudited(row)) return "nothing to audit";
  return row.masked ? "yes" : "no";
}

/** The masked changes of one strategy, out of the runs that were audited. */
export function maskedSummary(strategy: Strategy, rows: readonly MutantRow[]): string {
  if (!auditsMasking(strategy)) return "not audited";
  const audited = rows.filter((r) => r.strategy === strategy && wasAudited(r));
  if (audited.length === 0) return "nothing to audit";
  const masked = audited.filter((r) => r.masked).length;
  return `${String(masked)} in ${String(audited.length)} audited ${audited.length === 1 ? "run" : "runs"}`;
}
