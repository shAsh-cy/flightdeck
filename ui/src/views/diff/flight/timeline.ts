import { clamp01, DURATION } from "../../../design/motion";

/** When each part of the reveal happens, in milliseconds since the map was first seen. */
export interface Timeline {
  /** Construction lines are drawn from 0 to here, then the solid tracks start. */
  construction: number;
  perWaypoint: number;
  /** The last waypoint is reached. */
  arrival: number;
  /** Everything is settled and the loop stops. */
  end: number;
}

const FLIGHT = 1500;
const SLOWEST = 160;

export function timeline(count: number): Timeline {
  const perWaypoint = Math.min(SLOWEST, FLIGHT / Math.max(count - 1, 1));
  const arrival = DURATION.slow + perWaypoint * Math.max(count - 1, 0);
  return { construction: DURATION.slow, perWaypoint, arrival, end: arrival + DURATION.slow };
}

/** When the tracks reach a waypoint. */
export function arrivalAt(plan: Timeline, index: number): number {
  return plan.construction + plan.perWaypoint * index;
}

/** How far the solid tracks are, in waypoints: 2.5 is halfway from the third to the fourth. Negative before they start. */
export function reachAt(plan: Timeline, time: number): number {
  return time < plan.construction ? -1 : (time - plan.construction) / plan.perWaypoint;
}

/** 0 to 1 progress of something that starts at ``from`` and takes ``length``. */
export function progress(time: number, from: number, length: number): number {
  return clamp01((time - from) / length);
}
