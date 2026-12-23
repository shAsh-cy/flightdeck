import type { ReactNode } from "react";
import { faultsAt, type Waypoint } from "../../../lib/waypoints";
import { describeWaypoint } from "./describe";
import { MAP_INSET } from "./layout";

interface ScrubberProps {
  waypoints: readonly Waypoint[];
  selected: number;
  onSelect: (waypoint: number) => void;
  /** The replay button. */
  children: ReactNode;
}

/** Numbers that stay on a narrow screen: the ends and every fifth, unless it touches the last. */
export function keyTick(index: number, count: number): boolean {
  const last = count - 1;
  return index === 0 || index === last || ((index + 1) % 5 === 0 && last - index > 1);
}

function tickClass(waypoint: Waypoint, index: number, count: number, selected: number): string {
  const parts = ["tick"];
  if (!waypoint.same) parts.push("tick--differs");
  if (faultsAt(waypoint).length > 0) parts.push("tick--fault");
  if (index === selected) parts.push("tick--selected");
  if (keyTick(index, count)) parts.push("tick--key");
  return parts.join(" ");
}

function Ticks({ waypoints, selected }: { waypoints: readonly Waypoint[]; selected: number }) {
  const count = waypoints.length;
  const at = (i: number) => (count < 2 ? 0.5 : i / (count - 1));
  return (
    <span className="ticks" aria-hidden="true">
      {waypoints.map((waypoint, i) => (
        <span key={i} className={tickClass(waypoint, i, count, selected)} style={{ left: `calc(${String(MAP_INSET)}px + (100% - ${String(2 * MAP_INSET)}px) * ${at(i).toFixed(4)})` }}>
          {i + 1}
        </span>
      ))}
    </span>
  );
}

/** Visits any waypoint. The map, the walkthrough, the cards and the tape follow. */
export function Scrubber({ waypoints, selected, onSelect, children }: ScrubberProps) {
  const last = waypoints.length - 1;
  const position = `Waypoint ${String(selected + 1)} of ${String(waypoints.length)}`;
  const waypoint = waypoints[selected];
  const go = (to: number) => () => { onSelect(to); };
  return (
    <div className="scrubber" role="group" aria-label="Flight scrubber">
      <div className="scrubber__rail">
        <Ticks waypoints={waypoints} selected={selected} />
        <input
          type="range"
          className="scrubber__range"
          min={0}
          max={last}
          step={1}
          value={selected}
          disabled={last < 1}
          aria-label="Waypoint"
          aria-valuetext={waypoint === undefined ? position : `${position}: ${describeWaypoint(waypoint)}`}
          onChange={(event) => { onSelect(event.target.valueAsNumber); }}
        />
      </div>
      <div className="scrubber__controls">
        <button type="button" className="button" aria-label="Previous waypoint" disabled={selected === 0} onClick={go(selected - 1)}>Previous</button>
        <output className="scrubber__position" aria-live="off">{position}</output>
        <button type="button" className="button" aria-label="Next waypoint" disabled={selected >= last} onClick={go(selected + 1)}>Next</button>
        <span className="scrubber__replay">{children}</span>
      </div>
    </div>
  );
}
