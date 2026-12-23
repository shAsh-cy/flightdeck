// The gate and reliability views with the data the build ships: nothing is cut at any
// size, the page never scrolls sideways, and the board settles on its final text.
import { expect, test, type Page } from "@playwright/test";

const VIEWPORTS = [
  { width: 390, height: 844 },
  { width: 1366, height: 768 },
  { width: 1440, height: 900 },
] as const;
const THEMES = ["dark", "light"] as const;
const VIEWS = [
  { name: "gate", ready: ".board__table" },
  { name: "reliability", ready: ".band-chart" },
] as const;

async function open(page: Page, view: string, ready: string, theme: string): Promise<void> {
  await page.addInitScript((value) => { window.localStorage.setItem("flightdeck.theme", value); }, theme);
  await page.goto(`/#/${view}`);
  await expect(page.locator(ready).first()).toBeVisible({ timeout: 20_000 });
  await page.evaluate(() => document.fonts.ready);
  await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
}

/** Elements of the view whose content is wider than they are and is hidden or spills out. */
function cutText(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const cut: string[] = [];
    for (const el of document.querySelectorAll<HTMLElement>("#main *")) {
      if (!(el instanceof HTMLElement) || el.closest(".sr-only") !== null || el.closest("thead") !== null) continue;
      if (getComputedStyle(el).display === "inline" || el.clientWidth === 0) continue;
      if (el.scrollWidth > el.clientWidth + 1) cut.push(`${el.tagName}.${el.className}: ${String(el.scrollWidth)} > ${String(el.clientWidth)}: ${el.textContent.slice(0, 60)}`);
    }
    return cut;
  });
}

/** Chart text that leaves its chart, or two texts of one chart that overlap. */
function chartFaults(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const faults: string[] = [];
    for (const svg of document.querySelectorAll("svg.chart, svg.dial__face")) {
      const frame = svg.getBoundingClientRect();
      const boxes = [...svg.querySelectorAll("text")].map((t) => ({ text: t.textContent, box: t.getBoundingClientRect() }));
      for (const [i, a] of boxes.entries()) {
        if (a.box.left < frame.left - 1 || a.box.right > frame.right + 1 || a.box.bottom > frame.bottom + 1) faults.push(`outside: ${a.text}`);
        for (const b of boxes.slice(i + 1)) {
          const x = Math.min(a.box.right, b.box.right) - Math.max(a.box.left, b.box.left);
          const y = Math.min(a.box.bottom, b.box.bottom) - Math.max(a.box.top, b.box.top);
          if (x > 1 && y > 2) faults.push(`overlap: ${a.text} / ${b.text}`);
        }
      }
    }
    return faults;
  });
}

for (const viewport of VIEWPORTS) {
  for (const theme of THEMES) {
    for (const view of VIEWS) {
      test(`${view.name} cuts no text at ${String(viewport.width)}x${String(viewport.height)}, ${theme}`, async ({ page }) => {
        await page.setViewportSize(viewport);
        await page.emulateMedia({ reducedMotion: "reduce" });
        await open(page, view.name, view.ready, theme);
        for (const toggle of await page.getByRole("button", { name: /^Details for (M12|N1)$/ }).all()) await toggle.click();
        for (const summary of await page.locator("#main summary").all()) await summary.click();
        expect(await cutText(page)).toEqual([]);
        expect(await chartFaults(page)).toEqual([]);
        expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
      });
    }
  }
}

test("at 390 every value of a board row stands beside its label", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await open(page, "gate", ".board__table", "dark");
  const labels = await page.locator(".board__row").first().locator("td[data-label]").evaluateAll((cells) =>
    cells.map((c) => getComputedStyle(c, "::before").content).filter((c) => c !== "none"),
  );
  expect(labels).toEqual(['"Subject"', '"Trials"', '"Tokens"']);
});

test("every row without a diff says why, and every miss links to its decision", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await open(page, "gate", ".board__table", "dark");
  const rows = await page.locator(".board__row").all();
  expect(rows).toHaveLength(20);
  for (const row of rows) {
    const diffs = await row.getByRole("link", { name: /^Open diff for/ }).count();
    expect(await row.getByText(/^No diff: /).count()).toBe(1 - diffs);
    const missed = await row.getByText("MISSED", { exact: true }).count();
    expect(await row.getByRole("link", { name: /^Recorded decision for/ }).count()).toBe(missed);
  }
});

test("the leaves fall away once the board is in view, and leave the text uncovered", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await open(page, "gate", ".board__table", "dark");
  await expect(page.locator('[data-fps="board"]')).toHaveCount(1);
  const group = page.locator("tbody[data-flaps]").first();
  await group.scrollIntoViewIfNeeded();
  await expect(group).toHaveAttribute("data-flaps", "run");
  await expect
    .poll(() => group.evaluate((el) => el.getAnimations({ subtree: true }).filter((a) => a.playState !== "finished").length))
    .toBe(0);
  const leaf = await group.locator(".flap").first().evaluate((el) => getComputedStyle(el, "::after").opacity);
  expect(leaf).toBe("0");
});

test("the labelling view ships no labels", async ({ page }) => {
  await page.goto("/#/label");
  await expect(page.getByText(/^Trajectory 1 of \d+\. 0 labelled\.$/)).toBeVisible({ timeout: 20_000 });
});
