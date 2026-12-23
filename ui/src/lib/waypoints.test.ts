import { describe, expect, it } from "vitest";
import { fixtures } from "../test-utils";
import { faultsAt, leadFault, operatorWords, rowFaulted, waypointOfRow, waypointsOf } from "./waypoints";

describe("waypoints", () => {
  const scenario = fixtures.scenario();
  const waypoints = waypointsOf(scenario);

  it("covers every alignment row once, in order", () => {
    const rows = waypoints.flatMap((w) => w.rows).sort((a, b) => a - b);
    expect(rows).toEqual(scenario.alignment.map((_, i) => i));
  });

  it("puts what each side did at one place on one waypoint", () => {
    const at = waypoints.findIndex((w) => w.divergence);
    expect(at).toBe(3);
    expect(waypoints[at]).toMatchObject({ base: { title: "issue_refund" }, cand: { title: "issue_refund" }, same: false });
    expect(waypoints.slice(0, at).every((w) => w.same)).toBe(true);
  });

  it("finds the waypoint of a row, and the first one without a row", () => {
    expect(waypointOfRow(waypoints, 3)).toBe(3);
    expect(waypointOfRow(waypoints, null)).toBe(0);
    expect(waypointOfRow(waypoints, 999)).toBe(0);
  });

  it("names the fault at the divergence, else the last before it, else the first", () => {
    expect(leadFault(waypoints)).toMatchObject({ at: 3, mark: { operator: "timeout_after_commit" } });
    const mark = { operator: "latency", channel: "tool", target: "t", params_text: "" };
    const plain = waypoints.map((w, i) => ({ ...w, base: null, cand: w.cand === null ? null : { ...w.cand, faults: [1, 2, 5].includes(i) ? [mark] : [] } }));
    expect(leadFault(plain)?.at).toBe(2);
    expect(leadFault(plain.map((w) => ({ ...w, divergence: false })))?.at).toBe(1);
    expect(leadFault(waypointsOf(fixtures.identical()))).toBeNull();
  });

  it("knows which rows met a fault and words the operator", () => {
    expect(rowFaulted(scenario, 0)).toBe(false);
    expect(rowFaulted(scenario, 3)).toBe(true);
    expect(rowFaulted(scenario, 999)).toBe(false);
    expect(operatorWords("timeout_after_commit")).toBe("timeout after commit");
    expect(faultsAt({ rows: [0], base: null, cand: null, baseRow: null, candRow: null, same: true, divergence: false })).toEqual([]);
  });
});
