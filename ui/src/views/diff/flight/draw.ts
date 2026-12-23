import { DURATION, easeOut } from "../../../design/motion";
import { cssColor, type Frame } from "../../../design/useCanvas";
import { faultsAt, type Waypoint } from "../../../lib/waypoints";
import { besideRoute, pathTo, type MapLayout, type Point, type Track } from "./layout";
import { arrivalAt, progress, reachAt, type Timeline } from "./timeline";

/** Everything one frame of the map shows. Text is not here: it is DOM on top of the canvas. */
export interface Scene {
  layout: MapLayout;
  waypoints: readonly Waypoint[];
  plan: Timeline;
  selected: number;
  /** The waypoint the callout points at, and the y where its leader starts. */
  callout: { at: number; from: number; fault: boolean } | null;
  passed: { baseline: boolean; candidate: boolean };
}

export interface Palette {
  grid: string;
  bezel: string;
  baseline: string;
  candidate: string;
  fault: string;
  good: string;
  bad: string;
  text: string;
  surface: string;
}

export function palette(element: Element): Palette {
  return {
    grid: cssColor(element, "--grid-line"),
    bezel: cssColor(element, "--border-strong"),
    baseline: cssColor(element, "--track-baseline"),
    candidate: cssColor(element, "--track-candidate"),
    fault: cssColor(element, "--fault"),
    good: cssColor(element, "--good"),
    bad: cssColor(element, "--bad"),
    text: cssColor(element, "--text"),
    surface: cssColor(element, "--surface"),
  };
}

const RINGS = 5;
const FULL = Math.PI * 2;
/** The two tracks run side by side, this far from the shared route. */
const LANE = 2;

function circle(ctx: CanvasRenderingContext2D, { x, y }: Point, radius: number, part = 1): void {
  ctx.beginPath();
  ctx.arc(x, y, radius, -Math.PI / 2, -Math.PI / 2 + FULL * part);
}

function line(ctx: CanvasRenderingContext2D, points: readonly Point[]): void {
  ctx.beginPath();
  points.forEach(({ x, y }, i) => { if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y); });
  ctx.stroke();
}

function drawRings({ ctx, width, height, time }: Frame, scene: Scene, colours: Palette): void {
  const { centre } = scene.layout;
  const gap = Math.max(width, height) / RINGS / 1.4;
  const part = easeOut(progress(time, 0, scene.plan.construction));
  ctx.strokeStyle = colours.grid;
  ctx.lineWidth = 1;
  for (let ring = 1; ring <= RINGS + 1; ring += 1) {
    circle(ctx, centre, ring * gap, part);
    ctx.stroke();
  }
  line(ctx, [{ x: centre.x - width * part, y: centre.y }, { x: centre.x + width * part, y: centre.y }]);
  line(ctx, [{ x: centre.x, y: centre.y - height * part }, { x: centre.x, y: centre.y + height * part }]);
}

/** One faint turn of the sweep while the tracks are drawn; it is gone when they are settled. */
function drawSweep({ ctx, width, height, time }: Frame, scene: Scene, colours: Palette): void {
  const turn = progress(time, 0, scene.plan.end);
  if (turn >= 1) return;
  const { centre } = scene.layout;
  const fan = ctx.createConicGradient(-Math.PI / 2 + FULL * turn, centre.x, centre.y);
  fan.addColorStop(0, "transparent");
  fan.addColorStop(0.82, "transparent");
  fan.addColorStop(1, colours.baseline);
  ctx.save();
  ctx.globalAlpha = 0.14 * (1 - turn);
  ctx.fillStyle = fan;
  ctx.fillRect(0, 0, width, height);
  ctx.restore();
}

/** The blueprint: the dashed course of both tracks with a tick at every waypoint. */
function drawConstruction({ ctx, time }: Frame, scene: Scene, colours: Palette): void {
  const part = easeOut(progress(time, 0, scene.plan.construction));
  const course = (points: readonly Point[]) => pathTo(points, part * (points.length - 1));
  const { baseline, candidate } = scene.layout;
  ctx.save();
  ctx.globalAlpha = 0.55;
  ctx.strokeStyle = colours.bezel;
  ctx.lineWidth = 1;
  ctx.setLineDash([3, 5]);
  line(ctx, course(baseline.points));
  line(ctx, course(candidate.points));
  ctx.setLineDash([]);
  for (const { x, y } of baseline.points.slice(0, Math.ceil(part * baseline.points.length))) line(ctx, [{ x, y: y - 7 }, { x, y: y + 7 }]);
  ctx.restore();
}

function drawTrack({ ctx }: Frame, points: readonly Point[], reach: number, colour: string): void {
  ctx.strokeStyle = colour;
  ctx.lineWidth = 2.5;
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  line(ctx, pathTo(points, reach));
}

function diamond(ctx: CanvasRenderingContext2D, { x, y }: Point, r: number): void {
  ctx.beginPath();
  ctx.moveTo(x, y - r);
  ctx.lineTo(x + r, y);
  ctx.lineTo(x, y + r);
  ctx.lineTo(x - r, y);
  ctx.closePath();
}

function drawMark(ctx: CanvasRenderingContext2D, at: Point, shape: "circle" | "diamond", colour: string, fill: string, scale: number): void {
  if (shape === "circle") circle(ctx, at, 4.5 * scale);
  else diamond(ctx, at, 6 * scale);
  ctx.fillStyle = fill;
  ctx.strokeStyle = colour;
  ctx.lineWidth = 2;
  ctx.fill();
  ctx.stroke();
}

function drawWaypoints({ ctx, time }: Frame, scene: Scene, colours: Palette): void {
  scene.waypoints.forEach((waypoint, i) => {
    const scale = easeOut(progress(time, arrivalAt(scene.plan, i), DURATION.base));
    if (scale === 0) return;
    const base = scene.layout.baseline.points[i];
    const cand = scene.layout.candidate.points[i];
    if (base !== undefined && waypoint.base !== null) drawMark(ctx, base, "circle", colours.baseline, colours.surface, scale);
    if (cand !== undefined && waypoint.cand !== null && cand.y !== base?.y) drawMark(ctx, cand, "diamond", colours.candidate, colours.surface, scale);
  });
}

function affected(scene: Scene, i: number): Point[] {
  const waypoint = scene.waypoints[i];
  const sides = [
    { step: waypoint?.base, point: scene.layout.baseline.points[i] },
    { step: waypoint?.cand, point: scene.layout.candidate.points[i] },
  ];
  return sides.flatMap(({ step, point }) => (point !== undefined && (step?.faults ?? []).length > 0 ? [point] : []));
}

/** An amber triangle over every step that met an injected fault. */
function drawFaults({ ctx, time }: Frame, scene: Scene, colours: Palette): void {
  scene.waypoints.forEach((waypoint, i) => {
    const scale = easeOut(progress(time, arrivalAt(scene.plan, i), DURATION.slow));
    if (scale === 0 || faultsAt(waypoint).length === 0) return;
    for (const { x, y } of affected(scene, i)) {
      ctx.beginPath();
      ctx.moveTo(x, y - 9 * scale);
      ctx.lineTo(x + 8.5 * scale, y + 6 * scale);
      ctx.lineTo(x - 8.5 * scale, y + 6 * scale);
      ctx.closePath();
      ctx.fillStyle = colours.fault;
      ctx.fill();
    }
  });
}

/** The leader from the callout down to the tracks. */
function drawCallout({ ctx, time }: Frame, scene: Scene, colours: Palette): void {
  if (scene.callout === null) return;
  const { at, from, fault } = scene.callout;
  const part = easeOut(progress(time, arrivalAt(scene.plan, at), DURATION.slow));
  const points = fault ? affected(scene, at) : [scene.layout.baseline.points[at], scene.layout.candidate.points[at]].filter((p) => p !== undefined);
  const x = scene.layout.xs[at];
  if (x === undefined || points.length === 0 || part === 0) return;
  const to = Math.max(...points.map((p) => p.y));
  ctx.strokeStyle = fault ? colours.fault : colours.text;
  ctx.lineWidth = 1.5;
  ctx.setLineDash([2, 3]);
  line(ctx, [{ x, y: from }, { x, y: from + (to - from) * part }]);
  ctx.setLineDash([]);
}

function drawEnd({ ctx, time }: Frame, scene: Scene, track: Track, passed: boolean, colours: Palette): void {
  const last = track.points.length - 1;
  const at = track.points[last];
  const scale = easeOut(progress(time, arrivalAt(scene.plan, last), DURATION.slow));
  if (at === undefined || scale === 0) return;
  ctx.fillStyle = passed ? colours.good : colours.bad;
  circle(ctx, at, 9 * scale);
  ctx.fill();
  ctx.strokeStyle = colours.surface;
  ctx.lineWidth = 2;
  const r = 3.5 * scale;
  if (passed) line(ctx, [{ x: at.x - r, y: at.y }, { x: at.x - r / 4, y: at.y + r }, { x: at.x + r, y: at.y - r }]);
  else {
    line(ctx, [{ x: at.x - r, y: at.y - r }, { x: at.x + r, y: at.y + r }]);
    line(ctx, [{ x: at.x + r, y: at.y - r }, { x: at.x - r, y: at.y + r }]);
  }
}

/** The selected waypoint: a hairline over the full height and a ring on each side's step. */
function drawSelection({ ctx, height, time }: Frame, scene: Scene, colours: Palette): void {
  const alpha = progress(time, scene.plan.arrival, DURATION.slow);
  const x = scene.layout.xs[scene.selected];
  if (alpha === 0 || x === undefined) return;
  ctx.save();
  ctx.globalAlpha = alpha;
  ctx.strokeStyle = colours.text;
  ctx.lineWidth = 1;
  const { baseline, candidate } = scene.layout;
  const points = [baseline, candidate].flatMap((track) => (track.marks[scene.selected] === true ? track.points.slice(scene.selected, scene.selected + 1) : []));
  const lowest = Math.max(...points.map((p) => p.y), 0);
  line(ctx, [{ x, y: lowest + 14 }, { x, y: height }]);
  ctx.lineWidth = 2;
  for (const point of points) {
    circle(ctx, point, 14);
    ctx.stroke();
  }
  ctx.restore();
}

/** Draws the map at a moment of the reveal. Returns true until everything is settled. */
export function drawMap(frame: Frame, scene: Scene, colours: Palette): boolean {
  const reach = reachAt(scene.plan, frame.time);
  const { baseline, candidate, fork } = scene.layout;
  drawRings(frame, scene, colours);
  drawSweep(frame, scene, colours);
  drawConstruction(frame, scene, colours);
  drawTrack(frame, besideRoute(baseline.points, fork, -LANE), reach, colours.baseline);
  drawTrack(frame, besideRoute(candidate.points, fork, LANE), reach, colours.candidate);
  drawWaypoints(frame, scene, colours);
  drawCallout(frame, scene, colours);
  drawFaults(frame, scene, colours);
  drawEnd(frame, scene, baseline, scene.passed.baseline, colours);
  if (fork !== null || !scene.passed.candidate) drawEnd(frame, scene, candidate, scene.passed.candidate, colours);
  drawSelection(frame, scene, colours);
  return frame.time < scene.plan.end;
}
