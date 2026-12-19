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

/** What a decision means for this kind of change, in words, with a tone. */
export function decisionText(row: MutantRow): { tone: Tone; text: string } {
  if (row.decision === "inconclusive") return { tone: "warn", text: "Inconclusive" };
  if (row.decision === "error") return { tone: "warn", text: "Error" };
  if (row.kind === "mutant") {
    return row.decision === "regression" ? { tone: "good", text: "Regression, detected" } : { tone: "bad", text: "Pass, missed" };
  }
  return row.decision === "pass" ? { tone: "good", text: "Pass" } : { tone: "bad", text: "Regression, false alarm" };
}

const MISS: Record<MutantRow["miss_decision"], string> = {
  none: "",
  "fix-harness": "Decision: fix the harness.",
  "add-coverage": "Decision: add recorded coverage.",
  accept: "Decision: accepted.",
  pending: "Decision pending.",
};

export function missText(row: MutantRow): string {
  return [MISS[row.miss_decision], row.note].filter((s) => s !== "").join(" ");
}
