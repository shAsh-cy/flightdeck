import { mkdirSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { chooseTheme, photograph, serveData, skipLoadingScreen, type Theme } from "./fixtures";
import { STATES, type ViewState } from "./states";

const OUT = resolve(import.meta.dirname, "../../../docs/screenshots");
const VIEWPORTS = [
  { width: 1440, height: 900 },
  { width: 1366, height: 768 },
  { width: 390, height: 844 },
] as const;
const THEMES = ["light", "dark"] as const;

mkdirSync(OUT, { recursive: true });

async function breakStorage(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const fail = () => {
      throw new DOMException("storage disabled", "SecurityError");
    };
    Object.defineProperty(window, "localStorage", { get: fail, configurable: true });
  });
}

/** Opens the loading screen on a clock that stands still, then moves it into the sequence. */
async function openLoadingScreen(page: Page, s: ViewState, at: number): Promise<void> {
  await page.clock.install({ time: 0 });
  await page.clock.pauseAt(1000);
  await page.goto(`/${s.hash}`);
  await expect(page.locator(".power-on")).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  await page.clock.runFor(at);
}

async function open(page: Page, s: ViewState, theme: Theme): Promise<void> {
  if (s.init === "no-storage") await breakStorage(page);
  await chooseTheme(page, theme);
  await serveData(page, s.overrides);
  if (s.loadingScreenAt !== undefined) {
    await openLoadingScreen(page, s, s.loadingScreenAt);
    await expect(page.locator(s.ready).first()).toBeVisible();
    return;
  }
  await skipLoadingScreen(page);
  await page.goto(`/${s.hash}`);
  if (s.init === "no-storage" && theme === "light") await page.getByRole("switch", { name: "Night theme" }).click();
  if (s.model !== undefined) {
    await page.getByRole("combobox", { name: "Model" }).selectOption(s.model);
  }
  await expect(page.locator(s.ready).first()).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
}

async function expectHeroInViewport(page: Page, height: number, width: number): Promise<void> {
  const box = await page.locator(".hero").boundingBox();
  expect(box).not.toBeNull();
  if (box === null) return;
  expect(box.y).toBeGreaterThanOrEqual(0);
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.y + box.height).toBeLessThanOrEqual(height);
  expect(box.x + box.width).toBeLessThanOrEqual(width);
}

for (const viewport of VIEWPORTS) {
  for (const theme of THEMES) {
    for (const s of STATES) {
      const name = `${s.view}-${s.state}-${String(viewport.width)}x${String(viewport.height)}-${theme}`;
      test(name, async ({ page }) => {
        await page.setViewportSize(viewport);
        // The loading screen only exists with motion allowed; every other state is settled.
        await page.emulateMedia({ reducedMotion: s.loadingScreenAt === undefined ? "reduce" : "no-preference" });
        await open(page, s, theme);
        if (s.hero === true && viewport.width > 1000) await expectHeroInViewport(page, viewport.height, viewport.width);
        await photograph(page, resolve(OUT, `${name}.png`));
      });
    }
  }
}
