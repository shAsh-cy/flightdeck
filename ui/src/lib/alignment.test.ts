import { describe, expect, it } from "vitest";
import type { AlignedRow } from "../generated/results";
import { rowsOf, visualRows } from "./alignment";

const m = (i: number): AlignedRow => ({ op: "match", base: i, cand: i });
const b = (i: number): AlignedRow => ({ op: "base_only", base: i, cand: null });
const c = (i: number): AlignedRow => ({ op: "cand_only", base: null, cand: i });

describe("visualRows", () => {
  it("collapses runs of matches and pairs a baseline-only row with the next candidate-only row", () => {
    expect(visualRows([m(0), m(1), b(2), c(2), m(3), c(4), b(5)])).toEqual([
      { kind: "run", rows: [0, 1] },
      { kind: "change", rows: [2, 3], base: 2, cand: 3 },
      { kind: "match", row: 4 },
      { kind: "change", rows: [5], base: null, cand: 5 },
      { kind: "change", rows: [6], base: 6, cand: null },
    ]);
  });

  it("handles an empty alignment", () => {
    expect(visualRows([])).toEqual([]);
  });

  it("lists the rows of each visual row", () => {
    expect(rowsOf({ kind: "match", row: 3 })).toEqual([3]);
    expect(rowsOf({ kind: "run", rows: [0, 1] })).toEqual([0, 1]);
  });
});
