import { useEffect, useState } from "react";
import type { GateReport, Scenario } from "../../generated/results";
import { directionOf, ignoreShortcut } from "../../lib/keys";
import type { Resource } from "../../lib/useResource";
import { waypointOfRow, waypointsOf } from "../../lib/waypoints";
import { MagneticButton } from "../../shell/MagneticButton";
import { FlightMap } from "./flight/FlightMap";
import { Scrubber } from "./flight/Scrubber";
import { timeline } from "./flight/timeline";
import { HeroHead } from "./HeroHead";
import { Narration } from "./Narration";
import { currentRow, goToStep, initialSelection, selectRow, selectWaypoint, stepSelection, type Selection } from "./selection";
import { Tape } from "./Tape";
import { VerdictPanel } from "./VerdictPanel";
import { WaypointCards } from "./WaypointCards";
import "./hero.css";
import "./flight/map.css";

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

interface ScenarioDiffProps {
  scenario: Scenario;
  curated: boolean;
  notice: string;
  gate: Resource<GateReport>;
}

/** The hero (map, scrubber, cards, walkthrough, verdict) and the tape, on one selection. */
export function ScenarioDiff({ scenario, curated, notice, gate }: ScenarioDiffProps) {
  const [selection, setSelection] = useState(() => initialSelection(scenario));
  const [run, setRun] = useState(0);
  useNarrationKeys(scenario, setSelection);
  const waypoints = waypointsOf(scenario);
  const at = waypointOfRow(waypoints, currentRow(scenario, selection));
  const waypoint = waypoints[at];
  const go = (to: number) => {
    const target = waypoints[to];
    if (target !== undefined) setSelection(selectWaypoint(scenario, target));
  };
  const replay = () => {
    setSelection(initialSelection(scenario));
    setRun((n) => n + 1);
  };
  return (
    <>
      <section className="hero" aria-labelledby="hero-question">
        <HeroHead scenario={scenario} notice={notice} />
        <div className="hero__flight">
          <FlightMap key={run} scenario={scenario} curated={curated} waypoints={waypoints} selected={at} onSelect={go} />
          <Scrubber waypoints={waypoints} selected={at} onSelect={go}>
            <MagneticButton onClick={replay}>Replay the flight</MagneticButton>
          </Scrubber>
          {waypoint !== undefined && <WaypointCards waypoint={waypoint} number={at + 1} />}
        </div>
        <div className="hero__story">
          <Narration steps={scenario.narration} current={selection.step} onGo={(step) => { setSelection((s) => goToStep(scenario, step, s)); }} />
          <VerdictPanel key={run} scenario={scenario} gate={gate} delay={timeline(waypoints.length).end} />
        </div>
      </section>
      <Tape scenario={scenario} selected={selection.row} onSelect={(row) => { setSelection((s) => (s.row === row ? { ...s, row: null } : selectRow(scenario, row))); }} />
    </>
  );
}
