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

  it("never folds a match that met an injected fault into a run", () => {
    expect(visualRows([m(0), m(1), m(2), m(3)], (row) => row === 2)).toEqual([
      { kind: "run", rows: [0, 1] },
      { kind: "match", row: 2 },
      { kind: "match", row: 3 },
    ]);
  });

  it("never collapses a match that differs and shows it as a change of both sides", () => {
    const d = (i: number): AlignedRow => ({ op: "match", base: i, cand: i, differs: true });
    expect(visualRows([m(0), m(1), d(2), m(3), m(4)])).toEqual([
      { kind: "run", rows: [0, 1] },
      { kind: "change", rows: [2], base: 2, cand: 2 },
      { kind: "run", rows: [3, 4] },
    ]);
  });

  it("lays runs of baseline-only and candidate-only rows side by side", () => {
    expect(visualRows([m(0), b(1), b(2), b(3), c(1), c(2)])).toEqual([
      { kind: "match", row: 0 },
      { kind: "change", rows: [1, 4], base: 1, cand: 4 },
      { kind: "change", rows: [2, 5], base: 2, cand: 5 },
      { kind: "change", rows: [3], base: 3, cand: null },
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
