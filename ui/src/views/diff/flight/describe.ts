import type { Scenario } from "../../../generated/results";
import { candidateOutcome } from "../../../lib/verdict";
import { faultsAt, leadFault, operatorWords, type Waypoint } from "../../../lib/waypoints";

/** What the callout over the map says, and which waypoint it points at. */
export interface Callout {
  at: number;
  fault: boolean;
  title: string;
  detail: string;
}

export function calloutOf(waypoints: readonly Waypoint[]): Callout | null {
  const lead = leadFault(waypoints);
  const fork = waypoints.findIndex((w) => w.divergence);
  if (lead === null) {
    return fork < 0 ? null : { at: fork, fault: false, title: "The two runs part here", detail: "No fault was injected" };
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

export function outcomeLabels(scenario: Scenario): { baseline: string; candidate: string } {
  const baseline = scenario.baseline.outcome.verdict === "pass" ? "passes" : scenario.baseline.outcome.verdict;
  return { baseline: `Baseline: ${baseline}`, candidate: `Candidate: ${candidateOutcome(scenario)}` };
}

/** The map in words, for readers who do not see the canvas. */
export function describeMap(scenario: Scenario, waypoints: readonly Waypoint[]): string {
  const callout = calloutOf(waypoints);
  const labels = outcomeLabels(scenario);
  const fork = waypoints.findIndex((w) => w.divergence);
  const route = fork < 0 ? "Baseline and candidate share the whole route." : `Baseline and candidate share the route up to waypoint ${String(fork)} and part at waypoint ${String(fork + 1)}.`;
  const start = fork === 0 ? "Baseline and candidate part at the first waypoint." : route;
  const fault = callout?.fault === true ? ` ${callout.title}, at waypoint ${String(callout.at + 1)}.` : " No fault was injected.";
  return `Flight map with ${String(waypoints.length)} waypoints. ${start}${fault} ${labels.baseline}. ${labels.candidate}.`;
}

/** What the scrubber says about a waypoint, after its number. */
export function describeWaypoint(waypoint: Waypoint): string {
  const title = (waypoint.base ?? waypoint.cand)?.title ?? "";
  const faults = [...new Set(faultsAt(waypoint).map((f) => operatorWords(f.operator)))].join(", ");
  const parts = [title, waypoint.divergence ? "first divergence" : "", faults === "" ? "" : `injected fault: ${faults}`];
  return parts.filter((part) => part !== "").join(", ");
}
