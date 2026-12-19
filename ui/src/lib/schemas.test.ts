import { describe, expect, it } from "vitest";
import { copy, FIXTURES, fixtures } from "../test-utils";
import { checkEvidence, checkGate, checkLabels, checkMeta, checkReliability, checkScenario, checkScenarioIndex } from "./schemas";

describe("schemas", () => {
  it("accepts every fixture", () => {
    expect(checkMeta(FIXTURES["data/meta.json"], "meta").schema_version).toBe(1);
    expect(checkEvidence(FIXTURES["data/evidence.json"], "evidence").items).toHaveLength(4);
    expect(checkScenarioIndex(FIXTURES["data/scenarios/index.json"], "index")).toHaveLength(2);
    expect(checkReliability(FIXTURES["data/reliability.json"], "reliability").series.length).toBeGreaterThan(0);
    expect(checkGate(FIXTURES["data/gate.json"], "gate").rows.length).toBeGreaterThan(0);
    expect(checkLabels(FIXTURES["data/labels.json"], "labels").items).toHaveLength(3);
    expect(fixtures.scenario().first_divergence).toBe(3);
  });

  it("rejects a scenario without alignment", () => {
    const raw = copy(FIXTURES["data/scenarios/duplicate-refund.json"]) as Record<string, unknown>;
    delete raw.alignment;
    expect(() => checkScenario(raw, "scenario")).toThrow("scenario.alignment: expected a list");
  });

  it("rejects an alignment row that points at a missing step", () => {
    const s = fixtures.scenario();
    s.alignment[0] = { op: "match", base: 99, cand: 0 };
    expect(() => checkScenario(s, "scenario")).toThrow("scenario.alignment[0].base: expected the index of a recorded step");
  });

  it("rejects a first divergence or narration row outside the alignment", () => {
    const s = fixtures.scenario();
    s.first_divergence = 40;
    expect(() => checkScenario(s, "scenario")).toThrow("scenario.first_divergence");
    const t = fixtures.scenario();
    t.narration[0] = { row: -1, text: "x" };
    expect(() => checkScenario(t, "scenario")).toThrow("scenario.narration[0].row");
  });

  it("rejects an unknown step kind and a wrong status", () => {
    const s = fixtures.scenario() as unknown as { baseline: { steps: { kind: string }[] } };
    const first = s.baseline.steps[0];
    if (first) first.kind = "shell";
    expect(() => checkScenario(s, "scenario")).toThrow("scenario.baseline.steps[0].kind: expected one of");
    const r = fixtures.reliability() as unknown as { series: { status: string }[] };
    const series = r.series[0];
    if (series) series.status = "done";
    expect(() => checkReliability(r, "reliability")).toThrow("reliability.series[0].status");
  });
});
