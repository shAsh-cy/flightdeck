// Serves the test fixtures for every data/ request through route interception.
// The built site under test never contains data; nothing here reaches the network.
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, type Page, type Route } from "@playwright/test";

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

export type Theme = "light" | "dark";

/** Marks the loading screen as seen, so a test starts on the view itself. */
export async function skipLoadingScreen(page: Page): Promise<void> {
  await page.addInitScript(() => {
    window.sessionStorage.setItem("flightdeck.power-on", "seen");
  });
}

/** Opens in the given theme. Night is the default, so only day needs a stored choice. */
export async function chooseTheme(page: Page, theme: Theme): Promise<void> {
  if (theme === "dark") return;
  await page.addInitScript(() => {
    try {
      window.localStorage.setItem("flightdeck.theme", "light");
    } catch {
      // The states without storage use the switch on the page instead.
    }
  });
}

const SKY_SPANS_PAGE = "body{position:relative}body::before,body::after{position:absolute}";

/** A canvas draws only while it is in view: the particles below the first screen are visited once. */
async function drawParticles(page: Page): Promise<void> {
  const canvas = page.locator("canvas.particles");
  if ((await canvas.count()) === 0) return;
  await canvas.scrollIntoViewIfNeeded();
  const inked = () => canvas.evaluate((element: HTMLCanvasElement) => {
    const { width, height } = element;
    return element.getContext("2d")?.getImageData(0, 0, width, height).data.some((value) => value > 0) ?? false;
  });
  await expect.poll(inked).toBe(true);
  await page.evaluate(() => { window.scrollTo(0, 0); });
}

/**
 * Photographs the whole page. The sky is fixed to the window and the page is taller, so
 * for the picture it spans the page. The rule goes in as a constructed style sheet
 * because the site's content security policy refuses an injected one.
 */
export async function photograph(page: Page, path: string): Promise<void> {
  await page.evaluate((css) => {
    const sheet = new CSSStyleSheet();
    sheet.replaceSync(css);
    document.adoptedStyleSheets = [sheet];
  }, SKY_SPANS_PAGE);
  await drawParticles(page);
  await page.screenshot({ path, fullPage: true, animations: "disabled" });
}
