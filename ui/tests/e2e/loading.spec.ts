// The loading screen: once per session, on time, never in the way of an error.
import { expect, test, type Page } from "@playwright/test";
import { serveData, skipLoadingScreen } from "./fixtures";

/** Records when the loading screen enters and leaves the page, in the page's own time. */
async function timeScreen(page: Page): Promise<() => Promise<number>> {
  await page.addInitScript(() => {
    const w = window as unknown as { shown: number | null; gone: number | null };
    w.shown = null;
    w.gone = null;
    new MutationObserver(() => {
      const present = document.querySelector(".power-on") !== null;
      if (present) w.shown ??= performance.now();
      else if (w.shown !== null) w.gone ??= performance.now();
    }).observe(document, { childList: true, subtree: true });
  });
  return async () => {
    await page.waitForFunction(() => (window as unknown as { gone: number | null }).gone !== null);
    return page.evaluate(() => {
      const w = window as unknown as { shown: number; gone: number };
      return w.gone - w.shown;
    });
  };
}

/** Timers fire late on a busy machine; the sequence itself is planned to the millisecond in unit tests. */
const LATE = 250;

test.beforeEach(async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
});

test("shows values from the data for at least 500 ms, then the view", async ({ page }) => {
  await serveData(page);
  const shown = await timeScreen(page);
  await page.goto("/", { waitUntil: "commit" });
  await expect(page.locator(".check--ok").nth(1)).toHaveText(/Verify the evidence file.*Replay fidelity 744 of 744/);
  const duration = await shown();
  expect(duration).toBeGreaterThanOrEqual(500);
  expect(duration).toBeLessThanOrEqual(1200 + LATE);
  await expect(page.locator(".hero")).toBeVisible();
});

test("opens within 1.2 s when data is slow, on the view's own loading state", async ({ page }) => {
  await serveData(page, { "scenarios/index.json": "pending" });
  const shown = await timeScreen(page);
  await page.goto("/", { waitUntil: "commit" });
  expect(await shown()).toBeLessThanOrEqual(1200 + LATE);
  await expect(page.getByRole("status").filter({ hasText: "Loading scenarios" })).toBeVisible();
});

test("runs once per session", async ({ page }) => {
  await serveData(page);
  await page.goto("/");
  await expect(page.locator(".hero")).toBeVisible();
  await expect(page.locator(".power-on")).toHaveCount(0);
  await page.reload({ waitUntil: "commit" });
  await expect(page.locator(".hero")).toBeVisible();
  expect(await page.evaluate(() => document.querySelector(".power-on"))).toBeNull();
});

test("is skipped under reduced motion", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await serveData(page, { "scenarios/index.json": "pending" });
  await page.goto("/");
  await expect(page.getByRole("status").filter({ hasText: "Loading scenarios" })).toBeVisible();
  await expect(page.locator(".power-on")).toHaveCount(0);
});

test("leaves errors on the page", async ({ page }) => {
  await serveData(page, { "scenarios/index.json": { status: 500 } });
  await page.goto("/");
  await expect(page.locator(".state--error")).toContainText("Could not load the scenario index");
  await expect(page.locator(".power-on")).toHaveCount(0);
});

test("the magnetic button follows a mouse, and stays still under reduced motion", async ({ page }) => {
  await skipLoadingScreen(page);
  await serveData(page);
  await page.goto("/#/nowhere");
  const button = page.getByRole("link", { name: "Return to base" });
  const pulled = async () => {
    const box = await button.boundingBox();
    if (box === null) throw new Error("no button");
    await page.mouse.move(0, 0);
    await page.mouse.move(box.x + 8, box.y + 8, { steps: 3 });
    return button.evaluate((element) => element.style.transform);
  };
  expect(await pulled()).toMatch(/^translate\(-\d/);
  await page.mouse.move(0, 0);
  await page.emulateMedia({ reducedMotion: "reduce" });
  expect(await pulled()).toMatch(/^(|translate\(0px(, 0px)?\))$/);
});
