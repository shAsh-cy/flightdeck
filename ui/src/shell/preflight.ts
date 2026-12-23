import { useEffect, useState } from "react";
import type { Evidence, ScenarioIndexEntry, SiteMeta } from "../generated/results";
import { DURATION } from "../design/motion";
import { prefersReducedMotion } from "../lib/theme";
import type { Resource } from "../lib/useResource";

/** Milliseconds: the least and most time the loading screen may stay, its fade included. */
export const MIN_SHOWN = 500;
export const MAX_SHOWN = 1200;
export const FADE = DURATION.quick;

/** When each check may show its result, so that three quick answers read as a sequence. */
const REVEALS = [140, 260, 380] as const;
const MARKS = [...REVEALS, MIN_SHOWN, MAX_SHOWN - FADE] as const;

const SESSION_KEY = "flightdeck.power-on";

export type CheckState = "waiting" | "ok" | "failed";

export interface PreflightCheck {
  name: string;
  state: CheckState;
  /** A value read from the data, or what went wrong. */
  reading: string;
}

function toCheck<T>(name: string, resource: Resource<T>, read: (data: T) => string): PreflightCheck {
  if (resource.status === "loading") return { name, state: "waiting", reading: "" };
  if (resource.status === "error") return { name, state: "failed", reading: resource.error.message };
  return { name, state: "ok", reading: read(resource.data) };
}

function evidenceReading(evidence: Evidence): string {
  const first = evidence.items[0];
  return first === undefined ? "no items yet" : `${first.label} ${first.value}`;
}

export interface PreflightData {
  meta: Resource<SiteMeta>;
  evidence: Resource<Evidence>;
  scenarios: Resource<ScenarioIndexEntry[]>;
}

/** The checks, in order. Each one is work the site needs, not a pause. */
export function preflight({ meta, evidence, scenarios }: PreflightData): PreflightCheck[] {
  return [
    toCheck("Fetch site data", meta, (data) => `commit ${data.data_commit.slice(0, 7)}`),
    toCheck("Verify the evidence file", evidence, evidenceReading),
    toCheck("Build the scenario index", scenarios, (data) => `${String(data.length)} ${data.length === 1 ? "scenario" : "scenarios"}`),
  ];
}

/** Hides a result until its place in the sequence. */
export function revealed(checks: readonly PreflightCheck[], elapsed: number): PreflightCheck[] {
  return checks.map((check, i) => (elapsed >= (REVEALS[i] ?? 0) ? check : { ...check, state: "waiting", reading: "" }));
}

/** True once every check has answered and the minimum has passed, or when time is up. */
export function mayOpen(checks: readonly PreflightCheck[], elapsed: number): boolean {
  if (elapsed >= MAX_SHOWN - FADE) return true;
  return elapsed >= MIN_SHOWN && checks.every((check) => check.state !== "waiting");
}

/** Milliseconds since mounting, in the few steps the sequence needs. */
export function useSequenceClock(): number {
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    const timers = MARKS.map((mark) => window.setTimeout(() => { setElapsed(mark); }, mark));
    return () => { timers.forEach((timer) => { window.clearTimeout(timer); }); };
  }, []);
  return elapsed;
}

/** First visit of the session, with motion allowed. Unreadable storage cannot tell, so it skips. */
export function shouldPowerOn(): boolean {
  if (prefersReducedMotion()) return false;
  try {
    return window.sessionStorage.getItem(SESSION_KEY) === null;
  } catch {
    return false;
  }
}

export function rememberPowerOn(): void {
  try {
    window.sessionStorage.setItem(SESSION_KEY, "seen");
  } catch {
    // Without storage the screen is skipped by shouldPowerOn, so there is nothing to remember.
  }
}
