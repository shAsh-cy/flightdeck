import { useRef, type ReactNode } from "react";
import type { Scenario } from "../../../generated/results";
import { useCanvas } from "../../../design/useCanvas";
import type { Waypoint } from "../../../lib/waypoints";
import { calloutOf, describeMap, outcomeLabels, type Callout } from "./describe";
import { drawMap, palette, type Scene } from "./draw";
import { labelShare, mapLayout, nearestWaypoint, type MapLayout, type Track } from "./layout";
import { arrivalAt, timeline, type Timeline } from "./timeline";
import { useBox, useThemeName } from "./useBox";

interface FlightMapProps {
  scenario: Scenario;
  /** Chosen by the fault that sets the runs apart, so the callout may name it. */
  curated: boolean;
  waypoints: readonly Waypoint[];
  selected: number;
  onSelect: (waypoint: number) => void;
}

const CALLOUT_TOP = 8;
const CALLOUT_BOTTOM = 50;

interface LabelProps {
  /** Class suffix, for example "callout". */
  kind: string;
  x: number;
  top: number;
  delay: number;
  layout: MapLayout;
  children: ReactNode;
}

/** A text plate on the map, at the height ``top`` and touching ``x``. */
function MapLabel({ kind, x, top, delay, layout, children }: LabelProps) {
  const share = (labelShare(x, layout.width) * 100).toFixed(2);
  return (
    <p className={`map-label map-label--${kind}`} style={{ top, animationDelay: `${String(Math.round(delay))}ms` }}>
      <span className="map-label__plate" style={{ left: `${share}%`, transform: `translateX(-${share}%)` }}>{children}</span>
    </p>
  );
}

function CalloutLabel({ callout, layout, plan }: { callout: Callout; layout: MapLayout; plan: Timeline }) {
  return (
    <MapLabel kind={callout.fault ? "fault" : "plain"} x={layout.xs[callout.at] ?? 0} top={CALLOUT_TOP} delay={arrivalAt(plan, callout.at)} layout={layout}>
      <strong>{callout.title}</strong>
      <span className="map-label__detail">{callout.detail}</span>
    </MapLabel>
  );
}

function EndLabels({ scenario, layout, plan }: { scenario: Scenario; layout: MapLayout; plan: Timeline }) {
  const labels = outcomeLabels(scenario);
  const base = layout.baseline.points.at(-1);
  const cand = layout.candidate.points.at(-1);
  if (base === undefined || cand === undefined) return null;
  const arrival = (track: Track) => arrivalAt(plan, track.points.length - 1);
  return (
    <>
      <MapLabel kind="baseline" x={base.x} top={base.y - 38} delay={arrival(layout.baseline)} layout={layout}>{labels.baseline}</MapLabel>
      <MapLabel kind={scenario.candidate.outcome.verdict === "pass" ? "good" : "bad"} x={cand.x} top={cand.y + 14} delay={arrival(layout.candidate)} layout={layout}>
        {labels.candidate}
      </MapLabel>
    </>
  );
}

/** Both runs as tracks over one route. Mount it again to play the reveal again. */
export function FlightMap({ scenario, curated, waypoints, selected, onSelect }: FlightMapProps) {
  const box = useRef<HTMLDivElement>(null);
  const size = useBox(box);
  const layout = mapLayout(waypoints, size.width, size.height);
  const plan = timeline(waypoints.length);
  const callout = calloutOf(waypoints, curated);
  const scene: Scene = {
    layout,
    waypoints,
    plan,
    selected,
    callout: callout === null ? null : { at: callout.at, from: CALLOUT_BOTTOM, fault: callout.fault },
    passed: { baseline: scenario.baseline.outcome.verdict === "pass", candidate: scenario.candidate.outcome.verdict === "pass" },
  };
  // Read so that a theme change renders again: a new draw function wakes the canvas.
  const theme = useThemeName();
  const canvas = useCanvas((frame) => drawMap(frame, scene, palette(frame.ctx.canvas)));
  return (
    <div className="map" ref={box} data-theme-drawn={theme}>
      <canvas
        ref={canvas}
        className="map__canvas"
        role="img"
        aria-label={describeMap(scenario, waypoints, curated)}
        data-fps="hero"
        onClick={(event) => { onSelect(nearestWaypoint(layout.xs, event.nativeEvent.offsetX)); }}
      />
      {callout !== null && <CalloutLabel callout={callout} layout={layout} plan={plan} />}
      <EndLabels scenario={scenario} layout={layout} plan={plan} />
    </div>
  );
}
