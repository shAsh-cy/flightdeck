// Serves the test fixtures for every data/ request through route interception.
// The built site under test never contains data; nothing here reaches the network.
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import type { Page, Route } from "@playwright/test";

const FIXTURES = resolve(import.meta.dirname, "../../src/test-fixtures");
const REPO = resolve(import.meta.dirname, "../../..");

export type Json = unknown;

export function fixture(name: string): Json {
  return JSON.parse(readFileSync(resolve(FIXTURES, name), "utf8")) as Json;
}

/**
 * The build marks data stale when a newer commit changed results/ (vite.config.ts).
 * Fixture meta claims that commit, so only the stale states look stale.
 */
function currentResultsCommit(): string | null {
  try {
    const out = execFileSync("git", ["log", "-1", "--format=%h", "--", "results/"], { cwd: REPO, encoding: "utf8" }).trim();
    return out === "" ? null : out;
  } catch {
    return null;
  }
}

export function baseMeta(): Record<string, unknown> {
  const meta = fixture("meta.json") as Record<string, unknown>;
  const commit = currentResultsCommit();
  return commit === null ? meta : { ...meta, data_commit: commit };
}

/** What to answer for one data file: JSON, an HTTP status, or never (loading). */
export type Answer = { json: Json } | { status: number } | "pending";

export type Overrides = Record<string, Answer>;

function defaultAnswer(file: string): Answer {
  if (file === "meta.json") return { json: baseMeta() };
  return { json: fixture(file) };
}

async function answer(route: Route, reply: Answer): Promise<void> {
  if (reply === "pending") return;
  if ("status" in reply) {
    await route.fulfill({ status: reply.status, contentType: "text/plain", body: "error" });
    return;
  }
  await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(reply.json) });
}

export async function serveData(page: Page, overrides: Overrides = {}): Promise<void> {
  await page.route("**/data/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const file = path.slice(path.indexOf("/data/") + "/data/".length);
    let reply: Answer;
    try {
      reply = overrides[file] ?? defaultAnswer(file);
    } catch {
      reply = { status: 404 };
    }
    await answer(route, reply);
  });
}
