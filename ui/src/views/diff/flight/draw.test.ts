import { describe, expect, it } from "vitest";
import { SETTLED, type Frame } from "../../../design/useCanvas";
import { fixtures } from "../../../test-utils";
import type { StepView } from "../../../generated/results";
import { waypointsOf, type Waypoint } from "../../../lib/waypoints";
import { calloutOf, describeMap, describeWaypoint, partingReason } from "./describe";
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
  const callout = calloutOf(waypoints, true);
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
    expect(describeMap(scenario, waypointsOf(scenario), true)).toBe(
      "Flight map with 8 waypoints. Baseline and candidate share the route up to waypoint 3 and part at waypoint 4. " +
        "Flightdeck injected: timeout after commit, at waypoint 4. Baseline: passes. Candidate: 2 refunds for 1 order.",
    );
    const identical = fixtures.identical();
    expect(describeMap(identical, waypointsOf(identical), true)).toContain("share the whole route. No fault was injected.");
  });

  it("names where the runs part when that is not at the fault", () => {
    const waypoints = waypointsOf(fixtures.scenario());
    const later = waypoints.map((w, i) => ({ ...w, divergence: i === 5 }));
    expect(calloutOf(later, true)?.detail).toBe("On issue_refund; the two runs part at waypoint 6");
    expect(calloutOf(waypoints.map((w) => ({ ...w, divergence: false })), true)?.detail).toBe("On issue_refund; both runs went on as recorded");
    const clean = later.map((w) => ({ ...w, base: null, cand: null }));
    expect(calloutOf(clean, true)).toMatchObject({ at: 5, fault: false, detail: "No fault was injected" });
    expect(describeMap(fixtures.scenario(), waypoints.map((w, i) => ({ ...w, divergence: i === 0 })), true)).toContain("part at the first waypoint");
  });

  it("names no fault where the scenario was not chosen by one", () => {
    const scenario = fixtures.scenario();
    const waypoints = waypointsOf(scenario);
    expect(calloutOf(waypoints, false)).toEqual({ at: 3, fault: false, title: "The two runs part here", detail: "Different arguments for issue_refund" });
    const words = describeMap(scenario, waypoints, false);
    expect(words).toContain("part at waypoint 4. Faults were injected at waypoint 4. Baseline");
    expect(words).not.toContain("Flightdeck injected");
    expect(calloutOf(waypointsOf(fixtures.identical()), false)).toBeNull();
  });

  it("gives one short reason for the split, from the steps there", () => {
    const waypoints = waypointsOf(fixtures.scenario());
    const step = waypoints[3]?.base;
    if (step == null) throw new Error("the fixture has no baseline step at the split");
    const at = (fork: Partial<Waypoint>, rest: Waypoint[] = waypoints.slice(4)) => partingReason([...waypoints.slice(0, 3), { ...(waypoints[3] as Waypoint), ...fork }, ...rest], 3);
    const model = { ...step, kind: "model_call" as const, title: "model" };
    expect(at({ cand: null }, [])).toBe("The candidate stops here");
    // This candidate sends its issue_refund later, so it is not said to send none.
    expect(at({ cand: null })).toBe("The two sides take different steps");
    const callsOnly = waypoints.slice(4).filter((w) => w.cand?.kind === "tool_call");
    expect(at({ base: model, cand: null }, callsOnly)).toBe("The candidate has no step here");
    expect(at({ base: null, cand: step })).toBe("Only the candidate sends this issue_refund call");
    expect(at({ cand: step })).toBe("The same request, different answers");
    expect(at({ base: model, cand: { ...model, key: "other" } })).toBe("The model requests differ");
    const offered = { ...model, key: "other", request_text: "5 tools offered, without get_refund_status; 2 messages" };
    expect(at({ base: model, cand: offered })).toBe("Candidate's model without get_refund_status");
  });

  it("does not compare two unrelated steps that share a waypoint", () => {
    const refund = { ...(waypointsOf(fixtures.scenario())[3]?.base as StepView), status: "ok" as const };
    const failed = { ...refund, status: "fault" as const };
    const mail = { ...refund, title: "send_email" };
    const model = { ...refund, title: "model", kind: "model_call" as const };
    const point = (base: StepView | null, cand: StepView | null): Waypoint => ({ rows: [0], baseRow: 0, candRow: 0, base, cand, same: false, divergence: false });
    // The baseline tries the failed call again, the candidate goes on to its model.
    expect(partingReason([point(failed, failed), point(refund, model), point(model, null)], 1)).toBe("The candidate does not retry");
    // The baseline's call has no counterpart at all.
    expect(partingReason([point(model, model), point(refund, model), point(model, null)], 1)).toBe("The candidate sends no issue_refund call");
    // The candidate has one more call before the step the baseline takes here.
    expect(partingReason([point(mail, mail), point(model, mail), point(null, model)], 1)).toBe("Only the candidate sends this send_email call");
    expect(partingReason([point(refund, model), point(null, refund)], 0)).toBe("The two sides take different steps");
  });

  it("describes a waypoint for the scrubber", () => {
    const waypoints = waypointsOf(fixtures.scenario());
    expect(waypoints.slice(2, 4).map(describeWaypoint)).toEqual(["model", "issue_refund, first divergence, injected fault: timeout after commit"]);
  });
});
