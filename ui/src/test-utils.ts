// Test helpers: fixture data and a fetch stub that answers data/ requests from it.
import { vi } from "vitest";
import evidence from "./test-fixtures/evidence.json";
import gate from "./test-fixtures/gate.json";
import labels from "./test-fixtures/labels.json";
import meta from "./test-fixtures/meta.json";
import openItems from "./test-fixtures/open-items.json";
import reliability from "./test-fixtures/reliability.json";
import cleanReplay from "./test-fixtures/scenarios/clean-replay.json";
import duplicateRefund from "./test-fixtures/scenarios/duplicate-refund.json";
import scenarioIndex from "./test-fixtures/scenarios/index.json";
import type { GateReport, LabelSet, ReliabilityReport, Scenario } from "./generated/results";
import { checkGate, checkLabels, checkReliability, checkScenario } from "./lib/schemas";

export const FIXTURES: Record<string, unknown> = {
  "data/meta.json": meta,
  "data/evidence.json": evidence,
  "data/open-items.json": openItems,
  "data/reliability.json": reliability,
  "data/gate.json": gate,
  "data/labels.json": labels,
  "data/scenarios/index.json": scenarioIndex,
  "data/scenarios/duplicate-refund.json": duplicateRefund,
  "data/scenarios/clean-replay.json": cleanReplay,
};

/** A deep copy, so a test can change fixture data without affecting others. */
export function copy<T>(value: T): T {
  return structuredClone(value);
}

export const fixtures = {
  scenario: (): Scenario => checkScenario(copy(duplicateRefund), "scenario"),
  identical: (): Scenario => checkScenario(copy(cleanReplay), "scenario"),
  reliability: (): ReliabilityReport => checkReliability(copy(reliability), "reliability"),
  gate: (): GateReport => checkGate(copy(gate), "gate"),
  labels: (): LabelSet => checkLabels(copy(labels), "labels"),
};

/** What a stubbed request answers: data, an HTTP status, "network" (rejects), "bad-json" or "pending". */
export type Reply = { json: unknown } | { status: number } | "network" | "bad-json" | "pending";

function response(reply: Reply): Promise<Response> {
  if (reply === "pending") return new Promise<Response>(() => undefined);
  if (reply === "network") return Promise.reject(new TypeError("Failed to fetch"));
  if (reply === "bad-json") {
    return Promise.resolve({ ok: true, status: 200, json: () => Promise.reject(new SyntaxError("Unexpected token")) } as unknown as Response);
  }
  if ("status" in reply) return Promise.resolve({ ok: false, status: reply.status, json: () => Promise.resolve(null) } as unknown as Response);
  const body = copy(reply.json);
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) } as unknown as Response);
}

/** Stubs fetch. Unknown URLs answer 404. Returns the mock to inspect calls. */
export function stubFetch(overrides: Record<string, Reply> = {}) {
  const mock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    if (init?.signal?.aborted === true) return Promise.reject(new DOMException("aborted", "AbortError"));
    const known = FIXTURES[url];
    const reply: Reply = overrides[url] ?? (known === undefined ? { status: 404 } : { json: known });
    return response(reply);
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

/**
 * Lets React run passive effects scheduled by an update that happened outside act
 * (a resolved fetch), so window key listeners exist before a test presses keys.
 */
export async function settle(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 20));
}

/** Matches the shown command as a whole; CommandLine puts each of its words in a box. */
export function isCommand(text: string) {
  return (_: string, node: Element | null): boolean => node?.matches("code.command__text") === true && node.textContent === text;
}
