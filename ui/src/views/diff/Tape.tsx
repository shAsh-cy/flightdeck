import { useEffect, useRef, useState } from "react";
import type { Scenario } from "../../generated/results";
import { CommandLine } from "../../components/CommandLine";
import { scrollDelta, scrollWithin } from "../../lib/scroll";
import { tapeRows } from "../../lib/waypoints";
import { LaneHead } from "./LaneHead";
import { VisualRowView, type LaneContext } from "./Lanes";

/** Clears the sticky lane heads. */
const LANE_HEAD_PX = 64;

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

function TapeHead({ scenario }: { scenario: Scenario }) {
  const { baseline } = scenario;
  return (
    <div className="tape__head">
      <h2 id="tape-title" className="tape__title">Flight recorder: every recorded step</h2>
      <p className="tape__meta">
        Task <span className="mono">{baseline.task}</span>, fault plan <span className="mono">{baseline.fault_plan}</span>, seed {baseline.seed}, trial {baseline.trial}.
        Steps are aligned by request key.
      </p>
      {scenario.gate !== undefined && scenario.gate !== "" && <p className="conclusion__gate">{scenario.gate}</p>}
      <CommandLine command={scenario.command} label="Reproduce" />
    </div>
  );
}

interface TapeProps {
  scenario: Scenario;
  selected: number | null;
  onSelect: (row: number) => void;
}

/** The full record of both runs under the hero: matching steps fold, faults never do. */
export function Tape({ scenario, selected, onSelect }: TapeProps) {
  const lanes = useRef<HTMLDivElement>(null);
  const [expandedRuns, onToggleRun] = useRunToggle();
  useEffect(() => {
    if (selected !== null) scrollWithin(lanes.current, `[data-rows~="${String(selected)}"]`, (box, target) => scrollDelta(box, target, LANE_HEAD_PX));
  }, [selected]);
  const ctx: LaneContext = { scenario, selected, onSelect, expandedRuns, onToggleRun };
  return (
    <section className="tape" aria-labelledby="tape-title">
      <TapeHead scenario={scenario} />
      <div className="lanes" ref={lanes} role="region" tabIndex={0} aria-label="Aligned steps, baseline and candidate">
        <div className="lanes__head">
          <span className="gutter" aria-hidden="true" />
          <LaneHead lane="Baseline" trajectory={scenario.baseline} />
          <LaneHead lane="Candidate" trajectory={scenario.candidate} />
        </div>
        <ol className="lanes__rows">
          {tapeRows(scenario).map((visual, i) => <VisualRowView key={i} ctx={ctx} visual={visual} />)}
        </ol>
      </div>
    </section>
  );
}
