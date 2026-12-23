// Behaviour in a real browser: keyboard, history, no remote requests, no long tasks.
import { expect, test } from "@playwright/test";
import { serveData, skipLoadingScreen } from "./fixtures";

test.beforeEach(async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await skipLoadingScreen(page);
  await serveData(page);
});

test("loads only its own origin", async ({ page, baseURL }) => {
  const origins = new Set<string>();
  page.on("request", (request) => origins.add(new URL(request.url()).origin));
  await page.goto("/");
  await expect(page.locator(".row--divergence")).toBeVisible();
  expect([...origins]).toEqual([baseURL]);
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

test("the switch changes to day, and the choice survives a reload", async ({ page }) => {
  await page.goto("/");
  const night = page.getByRole("switch", { name: "Night theme" });
  await expect(night).toBeChecked();
  const sky = () => page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--bg"));
  const before = await sky();
  await night.click();
  await expect(night).not.toBeChecked();
  expect(await sky()).not.toBe(before);
  await expect(page.locator('meta[name="theme-color"]')).toHaveAttribute("content", "#cfe4f7");
  await page.reload();
  await expect(night).not.toBeChecked();
});

test("under reduced motion the whole page changes theme at once", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  await expect(page.locator(".evidence__list")).toBeVisible();
  const stale = await page.evaluate(() => {
    document.querySelector<HTMLElement>(".theme-switch")?.click();
    // By element, not by position: a panel that loads meanwhile adds elements.
    const atOnce = new Map([...document.querySelectorAll("body *")].map((element) => [element, getComputedStyle(element).color]));
    return new Promise<string[]>((done) => {
      setTimeout(() => {
        const changed = [...atOnce].filter(([element, colour]) => element.isConnected && getComputedStyle(element).color !== colour);
        done(changed.map(([element]) => `${element.tagName}.${element.getAttribute("class") ?? ""}`));
      }, 300);
    });
  });
  expect(stale).toEqual([]);
});

test("identifiers keep their characters: no ligatures, case changes or added spacing", async ({ page }) => {
  await page.goto("/#/gate");
  const command = page.locator(".command__text").first();
  await expect(command).toBeVisible();
  const style = await command.evaluate((element) => {
    const s = getComputedStyle(element);
    return [s.fontVariantLigatures, s.textTransform, s.letterSpacing, s.fontFamily.split(",")[0]];
  });
  expect(style).toEqual(["none", "none", "normal", '"B612 Mono"']);
  await page.evaluate(() => document.fonts.ready);
  expect(await page.evaluate(() => document.fonts.check('14px "B612 Mono"'))).toBe(true);
});

test("stacked tables show each value beside its label at 390 wide", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/#/reliability");
  const cell = page.locator(".table--stack td[data-label]:visible").first();
  await expect(cell).toBeVisible();
  // The label sits in the cell's left padding, so the value starts to the right of it.
  expect(await cell.evaluate((td) => parseFloat(getComputedStyle(td).paddingLeft))).toBeGreaterThan(100);
  for (const caption of await page.locator(".table--stack caption:visible").all()) {
    expect((await caption.boundingBox())?.width).toBeGreaterThan(300);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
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
