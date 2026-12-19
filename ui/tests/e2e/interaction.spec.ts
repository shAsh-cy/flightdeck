// Behaviour in a real browser: keyboard, history, no remote requests, no long tasks.
import { expect, test } from "@playwright/test";
import { serveData } from "./fixtures";

test.beforeEach(async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await serveData(page);
});

test("loads only its own origin", async ({ page }) => {
  const origins = new Set<string>();
  page.on("request", (request) => origins.add(new URL(request.url()).origin));
  await page.goto("/");
  await expect(page.locator(".row--divergence")).toBeVisible();
  expect([...origins]).toEqual(["http://127.0.0.1:4173"]);
});

test("keyboard: skip link first, then views, then narration keys", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("Step 2 of 5")).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: "Skip to content" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("#main")).toBeFocused();
  await page.keyboard.press("ArrowRight");
  await expect(page.getByText("Step 3 of 5")).toBeVisible();
  await page.keyboard.press("p");
  await expect(page.getByText("Step 2 of 5")).toBeVisible();
});

test("back and forward move between views", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator(".hero")).toBeVisible();
  await page.getByRole("link", { name: "Gate", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1, name: /Does the gate catch/ })).toBeVisible();
  await page.getByRole("link", { name: "Open diff for N2" }).click();
  await expect(page.getByText(/Identical: 7 of 7/)).toBeVisible();
  await page.goBack();
  await expect(page.getByRole("heading", { level: 1, name: /Does the gate catch/ })).toBeVisible();
  await page.goBack();
  await expect(page.locator(".row--divergence")).toBeVisible();
  await page.goForward();
  await expect(page).toHaveURL(/#\/gate$/);
});

test("no long task over 50 ms during interaction", async ({ page }) => {
  await page.addInitScript(() => {
    const w = window as unknown as { longTasks: number[] };
    w.longTasks = [];
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) w.longTasks.push(entry.duration);
    }).observe({ type: "longtask", buffered: false });
  });
  await page.goto("/");
  await expect(page.locator(".row--divergence")).toBeVisible();
  await page.evaluate(() => {
    (window as unknown as { longTasks: number[] }).longTasks = [];
  });
  for (const key of ["ArrowRight", "ArrowRight", "ArrowRight", "ArrowLeft", "ArrowLeft", "ArrowLeft"]) await page.keyboard.press(key);
  await page.getByRole("button", { name: /3 steps match/ }).click();
  await page.getByRole("link", { name: "Null change replays identically" }).click();
  await expect(page.getByText(/Identical: 7 of 7/)).toBeVisible();
  await page.getByRole("link", { name: "Reliability", exact: true }).click();
  await page.getByRole("combobox", { name: "Model" }).selectOption("simulated-c0.7");
  await page.getByRole("link", { name: "Gate", exact: true }).click();
  await expect(page.locator(".table--changes").first()).toBeVisible();
  await page.getByRole("link", { name: "Label", exact: true }).click();
  await expect(page.locator(".label-layout")).toBeVisible();
  await page.keyboard.press("1");
  await page.keyboard.press("ArrowRight");
  const longTasks = await page.evaluate(() => (window as unknown as { longTasks: number[] }).longTasks);
  expect(longTasks.filter((d) => d > 50)).toEqual([]);
});
