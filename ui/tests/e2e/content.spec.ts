// No unfinished text ships: the built files are scanned, and every view's headings read.
import { readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import { serveData, skipLoadingScreen } from "./fixtures";

const DIST = resolve(import.meta.dirname, "../../dist");
const UNFINISHED = /\blorem\b|\bplaceholder\b|\bTODO\b|\bTBD\b|\bcoming soon\b/gi;

function builtFiles(): string[] {
  const html = readdirSync(DIST).filter((f) => f.endsWith(".html"));
  const js = readdirSync(resolve(DIST, "assets")).filter((f) => f.endsWith(".js"));
  return [...html, ...js.map((f) => `assets/${f}`)];
}

test("built files hold no unfinished text", () => {
  const files = builtFiles();
  expect(files.length).toBeGreaterThan(2);
  const hits = files.flatMap((file) => {
    const text = readFileSync(resolve(DIST, file), "utf8");
    return [...text.matchAll(UNFINISHED)].map((m) => `${file}: ${text.slice(Math.max(0, m.index - 40), m.index + 40)}`);
  });
  expect(hits).toEqual([]);
});

test("built files hold no empty headings", () => {
  for (const file of builtFiles()) {
    const text = readFileSync(resolve(DIST, file), "utf8");
    expect(text, file).not.toMatch(/<h[1-6][^>]*>\s*<\/h[1-6]>/);
    expect(text, file).not.toMatch(/\(["'`]h[1-6]["'`],\s*\{\s*(children:\s*(""|``)\s*)?\}\)/);
  }
});

for (const hash of ["#/", "#/reliability", "#/gate", "#/label", "#/nowhere"]) {
  test(`every heading of ${hash} has words`, async ({ page }) => {
    await skipLoadingScreen(page);
    await serveData(page);
    await page.goto(`/${hash}`);
    await expect(page.locator("h1")).toBeVisible();
    await expect(page.locator(".evidence__list")).toBeVisible();
    const headings = await page.locator("h1, h2, h3, h4, h5, h6").allTextContents();
    expect(headings.length).toBeGreaterThan(1);
    expect(headings.filter((text) => text.trim() === "")).toEqual([]);
  });
}
