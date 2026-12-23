import { describe, expect, it } from "vitest";
import { fixtures } from "../../../test-utils";
import { waypointsOf, type Waypoint } from "../../../lib/waypoints";
import { besideRoute, labelShare, MAP_INSET, mapLayout, nearestWaypoint, pathTo, SAMPLES, trackBand, waypointX } from "./layout";

const SIZES = [[930, 245], [1004, 425], [358, 320]] as const;
const flight = waypointsOf(fixtures.scenario());

/** A flight of ``count`` waypoints that parts at ``fork``; the candidate stops after ``end``. */
function synthetic(count: number, fork: number, end = count): Waypoint[] {
  const step = flight[0]?.base ?? null;
  return Array.from({ length: count }, (_, i) => ({
    rows: [i], baseRow: i, candRow: i, base: step, cand: i < end ? step : null, same: i < fork, divergence: i === fork,
  }));
}

describe("mapLayout", () => {
  it.each(SIZES)("shares one route up to the fork and parts from there at %i by %i", (width, height) => {
    const { baseline, candidate, fork } = mapLayout(flight, width, height);
    expect(fork).toBe(3);
    baseline.points.forEach((point, i) => {
      const other = candidate.points[i];
      if (i < 3) expect(other).toEqual(point);
      else expect((other?.y ?? 0) - point.y).toBeGreaterThan(14);
    });
  });

  it.each(SIZES)("keeps every track between the label bands at %i by %i", (width, height) => {
    const { top, bottom } = trackBand(width, height);
    for (let count = 1; count <= 24; count += 1) {
      for (const fork of [-1, 0, Math.floor(count / 2), count - 1]) {
        const { baseline, candidate } = mapLayout(synthetic(count, fork), width, height);
        for (const { x, y } of [...baseline.points, ...candidate.points]) {
          expect(x).toBeGreaterThanOrEqual(MAP_INSET);
          expect(x).toBeLessThanOrEqual(width - MAP_INSET);
          expect(y).toBeGreaterThanOrEqual(top - 0.001);
          expect(y).toBeLessThanOrEqual(bottom + 0.001);
        }
      }
    }
  });

  it("ends the candidate's track at its last step", () => {
    const { candidate, baseline } = mapLayout(synthetic(7, 2, 5), 900, 300);
    expect(candidate.points).toHaveLength(5);
    expect(baseline.points).toHaveLength(7);
  });

  it("has no fork for an identical flight", () => {
    const layout = mapLayout(waypointsOf(fixtures.identical()), 900, 300);
    expect(layout.fork).toBeNull();
    expect(layout.candidate.points).toEqual(layout.baseline.points);
  });

  it("centres a single waypoint", () => {
    expect(waypointX(0, 1, 400)).toBe(200);
  });
});

describe("pathTo", () => {
  const points = [{ x: 0, y: 50 }, { x: 10, y: 40 }, { x: 20, y: 90 }, { x: 30, y: 100 }];

  it("draws nothing before the start and everything at the end", () => {
    expect(pathTo(points, -1)).toEqual([]);
    expect(pathTo([], 2)).toEqual([]);
    expect(pathTo(points, 0)).toEqual([points[0]]);
    const whole = pathTo(points, 99);
    expect(whole).toHaveLength(3 * SAMPLES + 1);
    expect(whole.at(-1)).toEqual(points[3]);
  });

  it("stops inside a leg for a fraction", () => {
    const part = pathTo(points, 1.5);
    expect(part.at(-1)?.x).toBeCloseTo(15);
  });

  it("never swings past the waypoints", () => {
    const ys = pathTo(points, 99).map((p) => p.y);
    expect(Math.min(...ys)).toBeGreaterThanOrEqual(40);
    expect(Math.max(...ys)).toBeLessThanOrEqual(100);
  });

  it("runs beside the route only until the fork", () => {
    expect(besideRoute(points, 2, 3).map((p) => p.y)).toEqual([53, 43, 90, 100]);
    expect(besideRoute(points, null, 3).map((p) => p.y)).toEqual([53, 43, 93, 103]);
  });
});

describe("labels and pointer", () => {
  it.each([0, 1, 40, 200, 358])("keeps a label touching x = %i and inside the map", (x) => {
    for (const label of [20, 150, 358]) {
      const left = (358 - label) * labelShare(x, 358);
      expect(left).toBeGreaterThanOrEqual(0);
      expect(left + label).toBeLessThanOrEqual(358);
      expect(left).toBeLessThanOrEqual(x + 0.001);
      expect(left + label).toBeGreaterThanOrEqual(x - 0.001);
    }
  });

  it("has no share before the map is measured", () => {
    expect(labelShare(10, 0)).toBe(0);
  });

  it("picks the nearest waypoint", () => {
    expect(nearestWaypoint([0, 10, 20], 14)).toBe(1);
    expect(nearestWaypoint([0, 10, 20], 999)).toBe(2);
  });
});
