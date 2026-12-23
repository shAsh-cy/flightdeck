// The landing view with the data the build ships. Sizes are checked on real scenarios,
// because their texts are longer than the fixtures'.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test, type Locator, type Page } from "@playwright/test";

interface Entry {
  id: string;
  curated?: boolean;
}

const INDEX = resolve(import.meta.dirname, "../../../site/data/scenarios/index.json");
const CURATED = (JSON.parse(readFileSync(INDEX, "utf8")) as Entry[]).filter((e) => e.curated !== false).map((e) => e.id);
const DESKTOP = [{ width: 1366, height: 768 }, { width: 1440, height: 900 }] as const;
const PHONE = { width: 390, height: 844 };

async function open(page: Page, id: string, reducedMotion: "reduce" | "no-preference" = "reduce"): Promise<void> {
  await page.emulateMedia({ reducedMotion });
  await page.goto(`/#/diff/${id}`);
  await expect(page.locator(".waypoint")).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
}

interface Rect {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

function rect(locator: Locator): Promise<Rect> {
  return locator.evaluate((e) => {
    const { left, top, right, bottom } = e.getBoundingClientRect();
    return { left, top, right, bottom };
  });
}

function expectInside(inner: Rect, outer: Rect): void {
  expect(inner.left).toBeGreaterThanOrEqual(outer.left - 0.5);
  expect(inner.top).toBeGreaterThanOrEqual(outer.top - 0.5);
  expect(inner.right).toBeLessThanOrEqual(outer.right + 0.5);
  expect(inner.bottom).toBeLessThanOrEqual(outer.bottom + 0.5);
}

const overlap = (a: Rect, b: Rect) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;

/** No text on the map is cut by its edge or covers another text. */
async function expectReadableLabels(page: Page): Promise<void> {
  const map = await rect(page.locator(".map"));
  const plates = await Promise.all((await page.locator(".map-label__plate").all()).map(rect));
  expect(plates.length).toBeGreaterThanOrEqual(2);
  plates.forEach((plate, i) => {
    expectInside(plate, map);
    for (const other of plates.slice(i + 1)) expect(overlap(plate, other)).toBe(false);
  });
}

test("the site ships five curated scenarios", () => {
  expect(CURATED).toHaveLength(5);
});

for (const id of CURATED) {
  for (const size of DESKTOP) {
    test(`${id}: hero, cards and verdict fit ${String(size.width)}x${String(size.height)} without scrolling`, async ({ page }) => {
      await page.setViewportSize(size);
      await open(page, id);
      const screen = { left: 0, top: 0, right: size.width, bottom: size.height };
      const hero = await rect(page.locator(".hero"));
      expectInside(hero, screen);
      for (const part of [".map", ".scrubber", ".waypoint", ".narration", ".verdict"]) expectInside(await rect(page.locator(part)), hero);
      // Nothing inside the cards or the verdict runs out of its frame.
      for (const part of [".waypoint", ".verdict"]) {
        expect(await page.locator(part).evaluate((e) => e.scrollHeight - e.clientHeight)).toBeLessThanOrEqual(0);
      }
      await expectReadableLabels(page);
      expect(await page.evaluate(() => window.scrollY)).toBe(0);
      if (id !== "identical-replay") await expect(page.locator(".waypoint--divergence")).toBeVisible();
      const line = await rect(page.locator('.narration__step[aria-current="step"]'));
      const list = await rect(page.locator(".narration__list"));
      expect(line.top).toBeGreaterThanOrEqual(list.top - 1);
      expect(line.top).toBeLessThan(list.bottom);
    });
  }

  test(`${id}: stacks at 390 without horizontal scroll`, async ({ page }) => {
    await page.setViewportSize(PHONE);
    await open(page, id);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(PHONE.width);
    await expectReadableLabels(page);
    for (const button of await page.locator(".scrubber button").all()) {
      const box = await rect(button);
      expect(box.bottom - box.top).toBeGreaterThanOrEqual(44);
    }
  });
}

/** Where the scrubber stands and how many waypoints it has: both follow from the shipped scenario. */
async function positionOf(slider: Locator): Promise<{ at: number; count: number }> {
  return { at: Number(await slider.inputValue()) + 1, count: Number(await slider.getAttribute("max")) + 1 };
}

test("the scrubber works from the keyboard and moves every part", async ({ page }) => {
  await page.setViewportSize(DESKTOP[0]);
  await open(page, "duplicate-refund");
  const slider = page.getByRole("slider", { name: "Waypoint" });
  const position = page.locator(".scrubber__position");
  const { at, count } = await positionOf(slider);
  await expect(page.locator(".waypoint__state")).toHaveText(`Waypoint ${String(at)}: the runs part here`);
  const parts = [page.locator('.narration__step[aria-current="step"]'), page.locator(".row--selected")];
  const before = await Promise.all(parts.map((part) => part.textContent()));
  await slider.focus();
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("ArrowRight");
  await expect(position).toHaveText(`Waypoint ${String(at + 2)} of ${String(count)}`);
  await expect(page.locator(".waypoint__state")).toContainText(`Waypoint ${String(at + 2)}:`);
  for (const [i, part] of parts.entries()) await expect(part).not.toHaveText(before[i] ?? "");
  await page.keyboard.press("Home");
  await expect(position).toHaveText(`Waypoint 1 of ${String(count)}`);
  await page.keyboard.press("End");
  await expect(position).toHaveText(`Waypoint ${String(count)} of ${String(count)}`);
  expect(await page.evaluate(() => window.scrollY)).toBe(0);
});

test("the current walkthrough line stays in view inside its panel", async ({ page }) => {
  await page.setViewportSize(DESKTOP[0]);
  await open(page, "pagination-stopped-early");
  const count = await page.locator(".narration__step").count();
  await page.locator("#main").focus();
  for (let i = 0; i < count; i += 1) {
    const line = await rect(page.locator('.narration__step[aria-current="step"]'));
    const list = await rect(page.locator(".narration__list"));
    expect(line.top).toBeGreaterThanOrEqual(list.top - 1);
    expect(line.top).toBeLessThan(list.bottom - 20);
    await page.keyboard.press("n");
  }
});

test.describe("touch", () => {
  test.use({ hasTouch: true, viewport: PHONE });

  test("the scrubber answers a tap on its rail and on its buttons", async ({ page }) => {
    await open(page, "duplicate-refund");
    const slider = page.getByRole("slider", { name: "Waypoint" });
    await slider.scrollIntoViewIfNeeded();
    const { count } = await positionOf(slider);
    const rail = await slider.boundingBox();
    if (rail === null) throw new Error("the scrubber has no box");
    await page.touchscreen.tap(rail.x + rail.width - 14, rail.y + rail.height / 2);
    await expect(page.locator(".scrubber__position")).toHaveText(`Waypoint ${String(count)} of ${String(count)}`);
    await page.getByRole("button", { name: "Previous waypoint" }).tap();
    await expect(page.locator(".scrubber__position")).toHaveText(`Waypoint ${String(count - 1)} of ${String(count)}`);
  });
});

test("the reveal plays, ends on the verdict, and plays again on request", async ({ page }) => {
  await page.setViewportSize(DESKTOP[0]);
  await open(page, "duplicate-refund", "no-preference");
  const verdict = page.locator(".verdict__body");
  await expect(verdict).toHaveCSS("opacity", "1", { timeout: 10_000 });
  await expect(page.getByRole("heading", { name: "REGRESSION caught" })).toBeVisible();
  await page.getByRole("button", { name: "Replay the flight" }).click();
  await expect(verdict).toHaveCSS("opacity", "0");
  await expect(verdict).toHaveCSS("opacity", "1", { timeout: 10_000 });
});

/** The columns of the canvas that hold ink, as shares of its width, and its pixels as one string. */
function inkOf(canvas: Locator): Promise<{ columns: number[]; picture: string }> {
  return canvas.evaluate((element) => {
    const { width, height } = element as HTMLCanvasElement;
    const data = (element as HTMLCanvasElement).getContext("2d")?.getImageData(0, 0, width, height).data ?? [];
    const columns = Array.from({ length: width }, (_, x) => x).filter((x) =>
      Array.from({ length: height }, (_, y) => data[(y * width + x) * 4 + 3] ?? 0).some((alpha) => alpha > 0),
    );
    return { columns: columns.map((x) => x / width), picture: (element as HTMLCanvasElement).toDataURL() };
  });
}

test("the replay particles settle into their count and stop", async ({ page }) => {
  await page.setViewportSize(DESKTOP[0]);
  await open(page, "duplicate-refund", "no-preference");
  const canvas = page.locator('[data-fps="particles"]');
  const count = await canvas.getAttribute("data-particles");
  await expect(page.locator(".evidence__item", { has: canvas })).toContainText(`${count ?? ""} of `);
  await canvas.scrollIntoViewIfNeeded();
  await page.waitForTimeout(2500);
  const settled = await inkOf(canvas);
  // Digits have clear columns between them; a scatter over the box does not leave one per gap.
  const gaps = settled.columns.filter((x, i) => i > 0 && x - (settled.columns[i - 1] ?? 0) > 0.015).length;
  expect(gaps).toBeGreaterThanOrEqual((count ?? "").length - 1);
  await page.waitForTimeout(300);
  expect((await inkOf(canvas)).picture).toBe(settled.picture);
});
