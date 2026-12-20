import type { AlignedRow } from "../generated/results";

/**
 * How alignment rows are laid out. The alignment itself comes precomputed from the
 * scenario file; this only groups rows for display: a run of two or more matches that
 * do not differ and met no injected fault can collapse, a match that differs (another response, fault or send
 * time) is shown as a change, and a baseline-only row followed by a candidate-only row
 * share one line.
 */
export type VisualRow =
  | { kind: "run"; rows: number[] }
  | { kind: "match"; row: number }
  | { kind: "change"; rows: number[]; base: number | null; cand: number | null };

function same(row: AlignedRow | undefined): boolean {
  return row?.op === "match" && row.differs !== true;
}

/** Whether an alignment row met an injected fault, which is never folded away. */
export type Faulted = (row: number) => boolean;

function matchRunEnd(alignment: readonly AlignedRow[], start: number, faulted: Faulted): number {
  let end = start;
  while (same(alignment[end]) && !faulted(end)) end += 1;
  return end;
}

function runOf(alignment: readonly AlignedRow[], start: number, op: AlignedRow["op"]): number[] {
  const rows: number[] = [];
  while (alignment[start + rows.length]?.op === op) rows.push(start + rows.length);
  return rows;
}

/**
 * The lines of a stretch of differences starting at ``i``: a match that differs is one
 * line; otherwise the baseline-only rows and the candidate-only rows after them are
 * laid side by side in order, so each step has the other side's step at that point next to it.
 */
function changesAt(alignment: readonly AlignedRow[], i: number): (VisualRow & { kind: "change" })[] {
  if (alignment[i]?.op === "match") return [{ kind: "change", rows: [i], base: i, cand: i }];
  const bases = runOf(alignment, i, "base_only");
  const cands = runOf(alignment, i + bases.length, "cand_only");
  return Array.from({ length: Math.max(bases.length, cands.length) }, (_, k) => {
    const base = bases[k] ?? null;
    const cand = cands[k] ?? null;
    return { kind: "change", rows: [base, cand].filter((r): r is number => r !== null), base, cand };
  });
}

export function visualRows(alignment: readonly AlignedRow[], faulted: Faulted = () => false): VisualRow[] {
  const out: VisualRow[] = [];
  let i = 0;
  while (i < alignment.length) {
    if (same(alignment[i]) && faulted(i)) {
      out.push({ kind: "match", row: i });
      i += 1;
    } else if (same(alignment[i])) {
      const end = matchRunEnd(alignment, i, faulted);
      const rows = Array.from({ length: end - i }, (_, n) => i + n);
      out.push(rows.length > 1 ? { kind: "run", rows } : { kind: "match", row: i });
      i = end;
    } else {
      const changes = changesAt(alignment, i);
      out.push(...changes);
      i += changes.reduce((n, c) => n + c.rows.length, 0);
    }
  }
  return out;
}

export function rowsOf(visual: VisualRow): number[] {
  return visual.kind === "match" ? [visual.row] : visual.rows;
}
