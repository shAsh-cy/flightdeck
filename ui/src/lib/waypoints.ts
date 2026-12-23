import type { FaultMark, Scenario, StepView, TrajectoryView } from "../generated/results";
import { rowsOf, visualRows, type VisualRow } from "./alignment";

/** One point of the flight: what each side did at the same place in the task. */
export interface Waypoint {
  /** The alignment rows shown here, in order. */
  rows: number[];
  base: StepView | null;
  cand: StepView | null;
  /** The alignment row of each side's step, null where the side has no step. */
  baseRow: number | null;
  candRow: number | null;
  /** The two sides made the same request and got the same answer. */
  same: boolean;
  divergence: boolean;
}

export function stepAt(trajectory: TrajectoryView, index: number | null | undefined): StepView | null {
  if (index === null || index === undefined) return null;
  return trajectory.steps.find((s) => s.index === index) ?? null;
}

/** Whether either side of an alignment row met an injected fault. */
export function rowFaulted(scenario: Scenario, row: number): boolean {
  const aligned = scenario.alignment[row];
  const sides = [stepAt(scenario.baseline, aligned?.base), stepAt(scenario.candidate, aligned?.cand)];
  return sides.some((step) => (step?.faults ?? []).length > 0);
}

export function tapeRows(scenario: Scenario): VisualRow[] {
  return visualRows(scenario.alignment, (row) => rowFaulted(scenario, row));
}

function waypoint(scenario: Scenario, rows: number[], baseRow: number | null, candRow: number | null, same: boolean): Waypoint {
  const side = (row: number | null) => (row === null ? undefined : scenario.alignment[row]);
  return {
    rows,
    baseRow,
    candRow,
    base: stepAt(scenario.baseline, side(baseRow)?.base),
    cand: stepAt(scenario.candidate, side(candRow)?.cand),
    same,
    divergence: scenario.first_divergence !== null && rows.includes(scenario.first_divergence),
  };
}

/** The lines of the tape with every run of matches unfolded. */
export function waypointsOf(scenario: Scenario): Waypoint[] {
  return tapeRows(scenario).flatMap((visual) =>
    visual.kind === "change"
      ? [waypoint(scenario, visual.rows, visual.base, visual.cand, false)]
      : rowsOf(visual).map((row) => waypoint(scenario, [row], row, row, true)),
  );
}

/** The waypoint that shows an alignment row; the first one when there is no such row. */
export function waypointOfRow(waypoints: readonly Waypoint[], row: number | null): number {
  return row === null ? 0 : Math.max(waypoints.findIndex((w) => w.rows.includes(row)), 0);
}

export interface FaultPoint {
  at: number;
  mark: FaultMark;
}

/** "timeout_after_commit" as words. */
export function operatorWords(operator: string): string {
  return operator.replaceAll("_", " ");
}

export function faultsAt(waypoint: Waypoint): FaultMark[] {
  return [...(waypoint.cand?.faults ?? []), ...(waypoint.base?.faults ?? [])];
}

/**
 * The fault to name on the map: the one met at the first divergence, else the last one
 * before it, else the first of the flight. Null when no fault was injected.
 */
export function leadFault(waypoints: readonly Waypoint[]): FaultPoint | null {
  const all = waypoints.flatMap((w, at) => faultsAt(w).slice(0, 1).map((mark) => ({ at, mark })));
  const divergence = waypoints.findIndex((w) => w.divergence);
  const before = divergence < 0 ? [] : all.filter((f) => f.at <= divergence);
  return before.at(-1) ?? all[0] ?? null;
}
