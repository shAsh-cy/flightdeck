import type { Scenario, StepView } from "../../../generated/results";
import { candidateOutcome } from "../../../lib/verdict";
import { faultsAt, leadFault, operatorWords, type Waypoint } from "../../../lib/waypoints";

/** What the callout over the map says, and which waypoint it points at. */
export interface Callout {
  at: number;
  fault: boolean;
  title: string;
  detail: string;
}

const OFFERED = /^\d+ tools? offered, ([^;]+)/;

const sameStep = (one: StepView, two: StepView): boolean => one.kind === two.kind && one.title === two.title;

/** Why the candidate does not take the step the baseline goes on with. */
function missingStep(waypoints: readonly Waypoint[], fork: number, base: StepView, later: readonly StepView[]): string {
  if (later.length === 0) return "The candidate stops here";
  const tried = waypoints.slice(0, fork).findLast((w) => w.base !== null && w.cand !== null && sameStep(w.base, base));
  if (tried?.cand != null && tried.cand.status !== "ok") return "The candidate does not retry";
  return base.kind === "tool_call" ? `The candidate sends no ${base.title} call` : "The candidate has no step here";
}

function differingStep(base: StepView, cand: StepView): string {
  const offered = OFFERED.exec(cand.request_text)?.[1];
  if (offered !== undefined) return `Candidate's model ${offered}`;
  if (base.key === cand.key) return "The same request, different answers";
  return cand.kind === "tool_call" ? `Different arguments for ${cand.title}` : "The model requests differ";
}

/**
 * One short reason for the split, from the steps where it happens. A waypoint can show two
 * unrelated steps side by side, so they are compared only when they are the same call.
 */
export function partingReason(waypoints: readonly Waypoint[], fork: number): string {
  const [split] = waypoints.slice(fork);
  const base = split?.base ?? null;
  const later = waypoints.slice(fork).flatMap((w) => w.cand ?? []);
  if (base !== null && !later.some((step) => sameStep(step, base))) return missingStep(waypoints, fork, base, later);
  const cand = split?.cand ?? null;
  return cand === null ? "The two sides take different steps" : besideStep(base, cand);
}

function besideStep(base: StepView | null, cand: StepView): string {
  if (base !== null && sameStep(base, cand)) return differingStep(base, cand);
  if (cand.kind === "tool_call") return `Only the candidate sends this ${cand.title} call`;
  return "The two sides take different steps";
}

/**
 * The fault is named only in a curated scenario: those are chosen by the fault that sets the
 * runs apart. In any other pair a fault near the split may have met both runs alike, so the
 * callout says where they part and leaves the faults to their markers.
 */
export function calloutOf(waypoints: readonly Waypoint[], curated: boolean): Callout | null {
  const lead = curated ? leadFault(waypoints) : null;
  const fork = waypoints.findIndex((w) => w.divergence);
  if (lead === null) {
    if (fork < 0) return null;
    const detail = curated ? "No fault was injected" : partingReason(waypoints, fork);
    return { at: fork, fault: false, title: "The two runs part here", detail };
  }
  const target = lead.mark.channel === "model" ? "the model call" : lead.mark.target;
  const parts = fork === lead.at ? "the two runs part here" : `the two runs part at waypoint ${String(fork + 1)}`;
  return {
    at: lead.at,
    fault: true,
    title: `Flightdeck injected: ${operatorWords(lead.mark.operator)}`,
    detail: `On ${target}; ${fork < 0 ? "both runs went on as recorded" : parts}`,
  };
}

function faultSentence(waypoints: readonly Waypoint[], callout: Callout | null): string {
  if (callout?.fault === true) return `${callout.title}, at waypoint ${String(callout.at + 1)}.`;
  const met = waypoints.flatMap((w, at) => (faultsAt(w).length > 0 ? [String(at + 1)] : []));
  return met.length === 0 ? "No fault was injected." : `Faults were injected at waypoint ${met.join(", ")}.`;
}

export function outcomeLabels(scenario: Scenario): { baseline: string; candidate: string } {
  const baseline = scenario.baseline.outcome.verdict === "pass" ? "passes" : scenario.baseline.outcome.verdict;
  return { baseline: `Baseline: ${baseline}`, candidate: `Candidate: ${candidateOutcome(scenario)}` };
}

/** The map in words, for readers who do not see the canvas. */
export function describeMap(scenario: Scenario, waypoints: readonly Waypoint[], curated: boolean): string {
  const callout = calloutOf(waypoints, curated);
  const labels = outcomeLabels(scenario);
  const fork = waypoints.findIndex((w) => w.divergence);
  const route = fork < 0 ? "Baseline and candidate share the whole route." : `Baseline and candidate share the route up to waypoint ${String(fork)} and part at waypoint ${String(fork + 1)}.`;
  const start = fork === 0 ? "Baseline and candidate part at the first waypoint." : route;
  return `Flight map with ${String(waypoints.length)} waypoints. ${start} ${faultSentence(waypoints, callout)} ${labels.baseline}. ${labels.candidate}.`;
}

/** What the scrubber says about a waypoint, after its number. */
export function describeWaypoint(waypoint: Waypoint): string {
  const title = (waypoint.base ?? waypoint.cand)?.title ?? "";
  const faults = [...new Set(faultsAt(waypoint).map((f) => operatorWords(f.operator)))].join(", ");
  const parts = [title, waypoint.divergence ? "first divergence" : "", faults === "" ? "" : `injected fault: ${faults}`];
  return parts.filter((part) => part !== "").join(", ");
}
