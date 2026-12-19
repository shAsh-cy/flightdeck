import type { Scenario } from "../../generated/results";
import type { Direction } from "../../lib/keys";

/** The narration step shown and the alignment row selected (null: none). */
export interface Selection {
  step: number;
  row: number | null;
}

/** Opens on the first divergence and the narration step that explains it. */
export function initialSelection(scenario: Scenario): Selection {
  const divergence = scenario.first_divergence;
  const step = scenario.narration.findIndex((n) => n.row === divergence);
  return { step: Math.max(step, 0), row: divergence };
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

/** Selecting a row also moves the narration to a step about that row, if there is one. */
export function selectRow(scenario: Scenario, current: Selection, row: number): Selection {
  const step = scenario.narration.findIndex((n) => n.row === row);
  return { step: step >= 0 ? step : current.step, row };
}
