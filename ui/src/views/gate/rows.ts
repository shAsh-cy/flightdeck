import type { MutantKind, MutantRow, Strategy } from "../../generated/results";
import type { Tone } from "../../lib/format";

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

export function scenarioOf(group: ChangeGroup): string | null {
  return Object.values(group.byStrategy).find((r) => r.scenario != null)?.scenario ?? null;
}

/** Why a change has no diff to open. */
export function noScenarioText(group: ChangeGroup): string {
  const rows = Object.values(group.byStrategy);
  if (!rows.some((r) => r.decision === "regression")) return "No diff: no strategy flagged it";
  return "No diff: no recorded pair of trajectories to show (docs/STATUS.md, known issues)";
}

/** What a decision means for this kind of change, in words, with a tone. */
export function decisionText(row: MutantRow): { tone: Tone; text: string } {
  if (row.decision === "inconclusive") return { tone: "warn", text: "Inconclusive" };
  if (row.decision === "error") return { tone: "warn", text: "Error" };
  if (row.kind === "mutant") {
    if (row.decision === "regression") return { tone: "good", text: "Regression, detected" };
    // A miss with a written decision is known and explained; one without is not.
    return row.miss_decision === "pending" || row.miss_decision === "none" ? { tone: "bad", text: "Pass, missed" } : { tone: "warn", text: "Pass, missed" };
  }
  return row.decision === "pass" ? { tone: "good", text: "Pass" } : { tone: "bad", text: "Regression, false alarm" };
}

const MISS: Record<MutantRow["miss_decision"], string> = {
  none: "",
  "fix-harness": "Miss decision: fix the harness.",
  "add-coverage": "Miss decision: add recorded coverage.",
  accept: "Miss decision: accepted, below the gate's resolution (docs/MUTANTS.md).",
  pending: "Miss decision pending.",
};

/** The written decision for a change some strategy missed; empty when none missed it. */
export function missText(group: ChangeGroup): string {
  const missed = Object.values(group.byStrategy).find((r) => r.miss_decision !== "none");
  return missed === undefined ? "" : MISS[missed.miss_decision];
}
