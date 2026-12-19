import type { AlignedRow } from "../generated/results";

/**
 * How alignment rows are laid out. The alignment itself comes precomputed from the
 * scenario file; this only groups rows for display: a run of two or more matches can
 * collapse, and a baseline-only row followed by a candidate-only row share one line.
 */
export type VisualRow =
  | { kind: "run"; rows: number[] }
  | { kind: "match"; row: number }
  | { kind: "change"; rows: number[]; base: number | null; cand: number | null };

function matchRunEnd(alignment: readonly AlignedRow[], start: number): number {
  let end = start;
  while (alignment[end]?.op === "match") end += 1;
  return end;
}

function changeAt(alignment: readonly AlignedRow[], i: number): VisualRow & { kind: "change" } {
  const row = alignment[i];
  const next = alignment[i + 1];
  if (row?.op === "base_only" && next?.op === "cand_only") {
    return { kind: "change", rows: [i, i + 1], base: i, cand: i + 1 };
  }
  return { kind: "change", rows: [i], base: row?.op === "base_only" ? i : null, cand: row?.op === "cand_only" ? i : null };
}

export function visualRows(alignment: readonly AlignedRow[]): VisualRow[] {
  const out: VisualRow[] = [];
  let i = 0;
  while (i < alignment.length) {
    if (alignment[i]?.op === "match") {
      const end = matchRunEnd(alignment, i);
      const rows = Array.from({ length: end - i }, (_, n) => i + n);
      out.push(rows.length > 1 ? { kind: "run", rows } : { kind: "match", row: i });
      i = end;
    } else {
      const change = changeAt(alignment, i);
      out.push(change);
      i += change.rows.length;
    }
  }
  return out;
}

export function rowsOf(visual: VisualRow): number[] {
  return visual.kind === "match" ? [visual.row] : visual.rows;
}
