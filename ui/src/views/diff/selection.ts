import type { Scenario } from "../../generated/results";
import type { Direction } from "../../lib/keys";
import { waypointsOf, type Waypoint } from "../../lib/waypoints";

/**
 * The one selection of the view: the narration line shown and the alignment row it is
 * about. The map, the scrubber, the hero's cards and the tape all read it. A null row
 * means the tape's card was closed; the map then stays at the narration line's row.
 */
export interface Selection {
  step: number;
  row: number | null;
}

/** Opens on the first divergence and the narration line that explains it. */
export function initialSelection(scenario: Scenario): Selection {
  const fork = waypointsOf(scenario).find((w) => w.divergence);
  return fork === undefined ? { step: 0, row: null } : selectWaypoint(scenario, fork);
}

/** The narration line about a row: its own line, else the last line before it (a line can cover several rows). */
function lineAbout(scenario: Scenario, row: number): number {
  const own = scenario.narration.findIndex((n) => n.row === row);
  return own >= 0 ? own : Math.max(scenario.narration.findLastIndex((n) => n.row <= row), 0);
}

export function stepSelection(scenario: Scenario, current: Selection, direction: Direction): Selection {
  const last = scenario.narration.length - 1;
  const step = Math.min(Math.max(current.step + (direction === "next" ? 1 : -1), 0), last);
  return goToStep(scenario, step, current);
}

export function goToStep(scenario: Scenario, step: number, current: Selection): Selection {
  const target = scenario.narration[step];
  return target === undefined ? current : { step, row: target.row };
}

export function selectRow(scenario: Scenario, row: number): Selection {
  return { step: lineAbout(scenario, row), row };
}

/**
 * Selecting a waypoint selects the first line told about any of its rows: where only one side
 * has an extra step, the walkthrough tells that step before the one beside it.
 */
export function selectWaypoint(scenario: Scenario, waypoint: Waypoint): Selection {
  const step = scenario.narration.findIndex((n) => waypoint.rows.includes(n.row));
  const row = scenario.narration[step]?.row;
  return row === undefined ? selectRow(scenario, waypoint.rows[0] ?? 0) : { step, row };
}

/** The row the map and the scrubber point at. */
export function currentRow(scenario: Scenario, selection: Selection): number {
  return selection.row ?? scenario.narration[selection.step]?.row ?? 0;
}
