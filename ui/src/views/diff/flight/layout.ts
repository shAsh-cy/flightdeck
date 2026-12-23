import { easeInOut, easeOut } from "../../../design/motion";
import type { Waypoint } from "../../../lib/waypoints";

/** Pure geometry of the flight map, in CSS pixels. Text sits in bands the tracks never enter. */
export interface Point {
  x: number;
  y: number;
}

export interface Track {
  /** One position per waypoint, up to the last waypoint of this side. */
  points: Point[];
  /** Whether the side has a step at each of those waypoints. */
  marks: boolean[];
}

export interface MapLayout {
  width: number;
  height: number;
  /** The x of every waypoint, shared with the scrubber's ticks. */
  xs: number[];
  baseline: Track;
  candidate: Track;
  /** The waypoint where the tracks part; null for an identical flight. */
  fork: number | null;
  /** Centre of the range rings. */
  centre: Point;
}

/** Space left and right of the first and last waypoint. The scrubber uses it too. */
export const MAP_INSET = 28;
/** The callout band at the top and the room for the baseline's end label below it. */
const CALLOUT_BAND = 54;
const END_LABEL = 38;
/** The candidate's outcome sits below its track: one line on a wide map, two or three on a narrow one. */
const OUTCOME_WIDE = 48;
const OUTCOME_NARROW = 76;
export const NARROW = 560;

export function waypointX(index: number, count: number, width: number): number {
  if (count < 2) return width / 2;
  return MAP_INSET + (index * (width - 2 * MAP_INSET)) / (count - 1);
}

/** Top and bottom limits of the tracks. */
export function trackBand(width: number, height: number): { top: number; bottom: number } {
  const top = CALLOUT_BAND + END_LABEL;
  const bottom = height - (width < NARROW ? OUTCOME_NARROW : OUTCOME_WIDE);
  return { top: Math.min(top, height / 2), bottom: Math.max(bottom, height / 2) };
}

function lastWith(waypoints: readonly Waypoint[], side: "base" | "cand"): number {
  return waypoints.findLastIndex((w) => w[side] !== null);
}

function track(waypoints: readonly Waypoint[], side: "base" | "cand", at: (i: number) => Point): Track {
  const shown = waypoints.slice(0, lastWith(waypoints, side) + 1);
  return { points: shown.map((_, i) => at(i)), marks: shown.map((w) => w[side] !== null) };
}

export function mapLayout(waypoints: readonly Waypoint[], width: number, height: number): MapLayout {
  const count = waypoints.length;
  const { top, bottom } = trackBand(width, height);
  const middle = top + (bottom - top) * 0.45;
  const fork = waypoints.findIndex((w) => w.divergence);
  const xs = waypoints.map((_, i) => waypointX(i, count, width));
  const route = (i: number) => middle + (top - middle) * easeInOut(count < 2 ? 1 : i / (count - 1));
  const deviation = (i: number) => (fork < 0 || i < fork ? 0 : easeOut((i - fork + 1) / (count - fork)));
  const baseline = track(waypoints, "base", (i) => ({ x: xs[i] ?? 0, y: route(i) }));
  const candidate = track(waypoints, "cand", (i) => ({ x: xs[i] ?? 0, y: route(i) + (bottom - route(i)) * deviation(i) }));
  const centre = fork < 0 ? { x: width / 2, y: route(count / 2) } : (candidate.points[fork] ?? baseline.points[fork] ?? { x: width / 2, y: middle });
  return { width, height, xs, baseline, candidate, fork: fork < 0 ? null : fork, centre };
}

/** Samples of the curve between two waypoints. */
export const SAMPLES = 10;

function rise(points: readonly Point[], i: number): number {
  const [from, to] = [points[i], points[i + 1]];
  return from === undefined || to === undefined || to.x === from.x ? 0 : (to.y - from.y) / (to.x - from.x);
}

/**
 * The slope of the curve at a waypoint: the harmonic mean of the legs on both sides, and level
 * where the direction changes, so the curve never swings past a waypoint.
 */
function slope(points: readonly Point[], i: number): number {
  const [before, after] = [rise(points, i - 1), rise(points, i)];
  return before * after <= 0 ? 0 : (2 * before * after) / (before + after);
}

/** The curve from waypoint ``i`` to the next one (cubic Hermite), ends included. */
export function segment(points: readonly Point[], i: number): Point[] {
  const [from, to] = [points[i], points[i + 1]];
  if (from === undefined || to === undefined) return [];
  const width = to.x - from.x;
  const [leave, arrive] = [slope(points, i) * width, slope(points, i + 1) * width];
  return Array.from({ length: SAMPLES + 1 }, (_, k) => {
    const t = k / SAMPLES;
    const share = t * t * (3 - 2 * t);
    return { x: from.x + width * t, y: from.y + (to.y - from.y) * share + leave * t * (1 - t) ** 2 - arrive * t * t * (1 - t) };
  });
}

/** The curve of a track from its first waypoint to ``reach`` waypoints along it (fractions allowed). */
export function pathTo(points: readonly Point[], reach: number): Point[] {
  const first = points[0];
  if (first === undefined || reach < 0) return [];
  const legs = Math.min(Math.ceil(reach), points.length - 1);
  return [first, ...Array.from({ length: legs }, (_, i) => segment(points, i).slice(1, Math.round(Math.min(reach - i, 1) * SAMPLES) + 1)).flat()];
}

/** The points a track is drawn through: beside the shared route, by ``shift``, until the tracks part. */
export function besideRoute(points: readonly Point[], fork: number | null, shift: number): Point[] {
  return points.map(({ x, y }, i) => ({ x, y: fork === null || i < fork ? y + shift : y }));
}

/** The waypoint nearest to a pointer position, for selecting on the map. */
export function nearestWaypoint(xs: readonly number[], x: number): number {
  return xs.reduce((best, value, i) => (Math.abs(value - x) < Math.abs((xs[best] ?? 0) - x) ? i : best), 0);
}

/**
 * How far along a label's own width its anchor sits, 0 to 1. A label shifted by this share of
 * the free space always touches its anchor and never leaves the map, whatever its text width.
 */
export function labelShare(x: number, width: number): number {
  return width > 0 ? Math.min(Math.max(x / width, 0), 1) : 0;
}
