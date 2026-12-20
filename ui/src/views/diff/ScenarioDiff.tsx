import { useEffect, useRef, useState, type RefObject } from "react";
import type { Scenario } from "../../generated/results";
import { visualRows } from "../../lib/alignment";
import { directionOf, ignoreShortcut } from "../../lib/keys";
import { prefersReducedMotion } from "../../lib/theme";
import { HeroHead } from "./HeroHead";
import { LaneHead } from "./LaneHead";
import { VisualRowView, type LaneContext } from "./Lanes";
import { Narration } from "./Narration";
import { goToStep, initialSelection, selectRow, stepSelection, type Selection } from "./selection";

/** Clears the sticky lane heads. */
const LANE_HEAD_PX = 48;

/** A row taller than the space left is aligned at its top, so the start of the step shows. */
/** Whether either side of an alignment row met an injected fault. */
function rowFaulted(scenario: Scenario, row: number): boolean {
  const aligned = scenario.alignment[row];
  if (aligned === undefined) return false;
  const faults = (steps: Scenario["baseline"]["steps"], i: number | null | undefined) =>
    i !== null && i !== undefined && (steps.find((step) => step.index === i)?.faults ?? []).length > 0;
  return faults(scenario.baseline.steps, aligned.base) || faults(scenario.candidate.steps, aligned.cand);
}

function scrollDelta(box: DOMRect, target: DOMRect): number {
  const tooTall = target.bottom - target.top > box.bottom - box.top - LANE_HEAD_PX - 16;
  if (target.top < box.top + LANE_HEAD_PX || (tooTall && target.top > box.top + LANE_HEAD_PX)) {
    return target.top - box.top - LANE_HEAD_PX;
  }
  return target.bottom > box.bottom ? target.bottom - box.bottom + 16 : 0;
}

/** Scrolls the lanes, and only the lanes, so the selected row is visible. */
function scrollRowIntoView(container: HTMLElement | null, row: number | null): void {
  if (container === null || row === null) return;
  const element = container.querySelector(`[data-rows~="${String(row)}"]`);
  if (element === null) return;
  const box = container.getBoundingClientRect();
  const target = element.getBoundingClientRect();
  const delta = scrollDelta(box, target);
  if (delta !== 0 && typeof container.scrollBy === "function") {
    container.scrollBy({ top: delta, behavior: prefersReducedMotion() ? "auto" : "smooth" });
  }
}

function useNarrationKeys(scenario: Scenario, setSelection: (update: (s: Selection) => Selection) => void): void {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const direction = directionOf(event.key);
      if (direction === null || ignoreShortcut(event)) return;
      event.preventDefault();
      setSelection((s) => stepSelection(scenario, s, direction));
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [scenario, setSelection]);
}

function useRunToggle(): [ReadonlySet<number>, (first: number) => void] {
  const [runs, setRuns] = useState<ReadonlySet<number>>(() => new Set());
  const toggle = (first: number) => {
    setRuns((current) => {
      const next = new Set(current);
      if (!next.delete(first)) next.add(first);
      return next;
    });
  };
  return [runs, toggle];
}

function useScrollToRow(ref: RefObject<HTMLDivElement | null>, row: number | null): void {
  useEffect(() => {
    scrollRowIntoView(ref.current, row);
  }, [ref, row]);
}

/** The hero: one scenario, its aligned lanes, the conclusion and the walkthrough. */
export function ScenarioDiff({ scenario, notice }: { scenario: Scenario; notice: string }) {
  const [selection, setSelection] = useState(() => initialSelection(scenario));
  const [expandedRuns, toggleRun] = useRunToggle();
  const lanesRef = useRef<HTMLDivElement>(null);
  useNarrationKeys(scenario, setSelection);
  useScrollToRow(lanesRef, selection.row);
  const ctx: LaneContext = {
    scenario,
    selected: selection.row,
    onSelect: (row) => {
      setSelection((s) => (s.row === row ? { ...s, row: null } : selectRow(scenario, s, row)));
    },
    expandedRuns,
    onToggleRun: toggleRun,
  };
  return (
    <section className="hero" aria-labelledby="hero-question">
      <HeroHead scenario={scenario} notice={notice} />
      <div className="hero__body">
        <div className="lanes" ref={lanesRef} role="region" tabIndex={0} aria-label="Aligned steps, baseline and candidate">
          <div className="lanes__head">
            <span className="gutter" aria-hidden="true" />
            <LaneHead lane="Baseline" trajectory={scenario.baseline} />
            <LaneHead lane="Candidate" trajectory={scenario.candidate} />
          </div>
          <ol className="lanes__rows">
            {visualRows(scenario.alignment, (row) => rowFaulted(scenario, row)).map((visual, i) => <VisualRowView key={i} ctx={ctx} visual={visual} />)}
          </ol>
        </div>
        <Narration steps={scenario.narration} current={selection.step} onGo={(step) => { setSelection((s) => goToStep(scenario, step, s)); }} />
      </div>
    </section>
  );
}
