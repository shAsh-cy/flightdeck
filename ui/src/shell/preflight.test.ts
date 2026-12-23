import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Evidence, ScenarioIndexEntry, SiteMeta } from "../generated/results";
import { LoadError } from "../lib/load";
import type { Resource } from "../lib/useResource";
import { FADE, MAX_SHOWN, mayOpen, MIN_SHOWN, preflight, rememberPowerOn, revealed, shouldPowerOn, type PreflightData } from "./preflight";

const META: Resource<SiteMeta> = { status: "ready", data: { schema_version: 1, data_commit: "a17748ce751c", command: "make report" } };
const ITEM = { id: "replay-fidelity", label: "Replay fidelity", value: "744 of 744", detail: "", command: "", status: "measured", simulated: true, source: "" } as const;
const EVIDENCE: Resource<Evidence> = { status: "ready", data: { items: [ITEM] } };
const SCENARIOS: Resource<ScenarioIndexEntry[]> = { status: "ready", data: [{ id: "a", title: "A", file: "a.json" }] };
const READY: PreflightData = { meta: META, evidence: EVIDENCE, scenarios: SCENARIOS };

beforeEach(() => { window.sessionStorage.clear(); });
afterEach(() => { window.sessionStorage.clear(); });

describe("preflight checks", () => {
  it("read their values from the data", () => {
    expect(preflight(READY).map((c) => [c.state, c.reading])).toEqual([
      ["ok", "commit a17748c"],
      ["ok", "Replay fidelity 744 of 744"],
      ["ok", "1 scenario"],
    ]);
  });

  it("say what failed, what waits and what is empty", () => {
    const checks = preflight({
      meta: { status: "error", error: new LoadError("fetch", "data/meta.json", "HTTP 500") },
      evidence: { status: "ready", data: { items: [] } },
      scenarios: { status: "loading" },
    });
    expect(checks.map((c) => [c.state, c.reading])).toEqual([["failed", "HTTP 500"], ["ok", "no items yet"], ["waiting", ""]]);
  });

  it("appear one after another", () => {
    const shown = (elapsed: number) => revealed(preflight(READY), elapsed).filter((c) => c.state === "ok").length;
    expect([0, 140, 260, 380].map(shown)).toEqual([0, 1, 2, 3]);
  });
});

describe("opening", () => {
  const waiting = preflight({ ...READY, scenarios: { status: "loading" } });

  it("waits for the minimum even when every check has answered", () => {
    expect(mayOpen(preflight(READY), MIN_SHOWN - 1)).toBe(false);
    expect(mayOpen(preflight(READY), MIN_SHOWN)).toBe(true);
  });

  it("does not wait past the maximum, its fade included, for slow data", () => {
    expect(mayOpen(waiting, MIN_SHOWN)).toBe(false);
    expect(mayOpen(waiting, MAX_SHOWN - FADE)).toBe(true);
  });

  it("does not wait for a check that failed", () => {
    expect(mayOpen(preflight({ ...READY, meta: { status: "error", error: new LoadError("fetch", "x", "HTTP 500") } }), MIN_SHOWN)).toBe(true);
  });
});

describe("once per session", () => {
  it("runs on the first visit only", () => {
    expect(shouldPowerOn()).toBe(true);
    rememberPowerOn();
    expect(shouldPowerOn()).toBe(false);
  });

  it("is skipped under reduced motion", () => {
    vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true })));
    expect(shouldPowerOn()).toBe(false);
  });

  it("is skipped, without an error, when session storage is unreadable", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("denied"); });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("denied"); });
    expect(shouldPowerOn()).toBe(false);
    expect(rememberPowerOn).not.toThrow();
  });
});
