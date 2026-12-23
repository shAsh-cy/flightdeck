import { describe, expect, it } from "vitest";
import { SETTLED, type Frame } from "../../../design/useCanvas";
import { fixtures } from "../../../test-utils";
import { waypointsOf } from "../../../lib/waypoints";
import { calloutOf, describeMap, describeWaypoint } from "./describe";
import { drawMap, palette, type Palette, type Scene } from "./draw";
import { mapLayout } from "./layout";
import { arrivalAt, reachAt, timeline } from "./timeline";

const COLOURS: Palette = { grid: "grid", bezel: "bezel", baseline: "cyan", candidate: "magenta", fault: "amber", good: "green", bad: "red", text: "white", surface: "surface" };

/** Records which colour each path was filled or stroked with. */
function recorder(time: number) {
  const inks: string[] = [];
  const canvas = document.createElement("canvas");
  const state: Record<string, unknown> = { canvas, fillStyle: "", strokeStyle: "" };
  const ctx = new Proxy(state, {
    get(target, key: string) {
      if (key in target) return target[key];
      if (key === "createConicGradient") return () => ({ addColorStop: () => undefined });
      return () => {
        if (key === "fill") inks.push(`fill ${String(target.fillStyle)}`);
        if (key === "stroke") inks.push(`stroke ${String(target.strokeStyle)}`);
      };
    },
  });
  return { frame: { ctx: ctx as unknown as CanvasRenderingContext2D, width: 900, height: 300, time } satisfies Frame, inks };
}

function sceneOf(scenario = fixtures.scenario()): Scene {
  const waypoints = waypointsOf(scenario);
  const callout = calloutOf(waypoints);
  return {
    layout: mapLayout(waypoints, 900, 300),
    waypoints,
    plan: timeline(waypoints.length),
    selected: 3,
    callout: callout === null ? null : { at: callout.at, from: 50, fault: callout.fault },
    passed: { baseline: true, candidate: scenario.candidate.outcome.verdict === "pass" },
  };
}

describe("drawMap", () => {
  it("draws the blueprint first: no fault, end or selection yet", () => {
    const { frame, inks } = recorder(100);
    expect(drawMap(frame, sceneOf(), COLOURS)).toBe(true);
    expect(inks).toContain("stroke bezel");
    expect(inks.filter((ink) => /amber|red|green|white/.test(ink))).toEqual([]);
  });

  it("settles with both tracks, the fault, both ends and the selection, and then stops", () => {
    const { frame, inks } = recorder(SETTLED);
    expect(drawMap(frame, sceneOf(), COLOURS)).toBe(false);
    for (const ink of ["stroke cyan", "stroke magenta", "fill amber", "stroke amber", "fill green", "fill red", "stroke white"]) expect(inks).toContain(ink);
  });

  it("marks a fault only once the tracks have reached it", () => {
    const scene = sceneOf();
    const before = recorder(arrivalAt(scene.plan, 3) - 1);
    drawMap(before.frame, scene, COLOURS);
    expect(before.inks).not.toContain("fill amber");
    const after = recorder(arrivalAt(scene.plan, 3) + 50);
    drawMap(after.frame, scene, COLOURS);
    expect(after.inks).toContain("fill amber");
  });

  it("ends an identical flight green, with no fault", () => {
    const { frame, inks } = recorder(SETTLED);
    drawMap(frame, sceneOf(fixtures.identical()), COLOURS);
    expect(inks).toContain("fill green");
    expect(inks).not.toContain("fill red");
    expect(inks).not.toContain("fill amber");
  });

  it("reads every colour from a token", () => {
    const element = document.createElement("div");
    element.style.setProperty("--fault", " orange ");
    document.body.append(element);
    expect(palette(element).fault).toBe("orange");
    element.remove();
  });
});

describe("timeline", () => {
  it("keeps the reveal under three seconds whatever the flight's length", () => {
    for (const count of [1, 2, 7, 12, 40]) {
      const plan = timeline(count);
      expect(plan.end).toBeLessThan(3000);
      expect(arrivalAt(plan, count - 1)).toBeCloseTo(plan.arrival);
      expect(reachAt(plan, 0)).toBe(-1);
      expect(reachAt(plan, plan.arrival)).toBeCloseTo(count - 1);
    }
  });
});

describe("describe", () => {
  it("tells the flight in words", () => {
    const scenario = fixtures.scenario();
    expect(describeMap(scenario, waypointsOf(scenario))).toBe(
      "Flight map with 8 waypoints. Baseline and candidate share the route up to waypoint 3 and part at waypoint 4. " +
        "Flightdeck injected: timeout after commit, at waypoint 4. Baseline: passes. Candidate: 2 refunds for 1 order.",
    );
    const identical = fixtures.identical();
    expect(describeMap(identical, waypointsOf(identical))).toContain("share the whole route. No fault was injected.");
  });

  it("names where the runs part when that is not at the fault", () => {
    const waypoints = waypointsOf(fixtures.scenario());
    const later = waypoints.map((w, i) => ({ ...w, divergence: i === 5 }));
    expect(calloutOf(later)?.detail).toBe("On issue_refund; the two runs part at waypoint 6");
    expect(calloutOf(waypoints.map((w) => ({ ...w, divergence: false })))?.detail).toBe("On issue_refund; both runs went on as recorded");
    const clean = later.map((w) => ({ ...w, base: null, cand: null }));
    expect(calloutOf(clean)).toMatchObject({ at: 5, fault: false, detail: "No fault was injected" });
    expect(describeMap(fixtures.scenario(), waypoints.map((w, i) => ({ ...w, divergence: i === 0 })))).toContain("part at the first waypoint");
  });

  it("describes a waypoint for the scrubber", () => {
    const waypoints = waypointsOf(fixtures.scenario());
    expect(waypoints.slice(2, 4).map(describeWaypoint)).toEqual(["model", "issue_refund, first divergence, injected fault: timeout after commit"]);
  });
});
