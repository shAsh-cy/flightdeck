// Screenshots of the main views with the data the build ships: site/data, copied into
// the build by `make ui-build`. No route is intercepted, so what is shown is what the
// published site shows.
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import { chooseTheme, photograph, skipLoadingScreen } from "./fixtures";

const OUT = resolve(import.meta.dirname, "../../../docs/screenshots");
const VIEWPORTS = [
  { width: 1440, height: 900 },
  { width: 1366, height: 768 },
  { width: 390, height: 844 },
] as const;
const THEMES = ["light", "dark"] as const;

const VIEWS = [
  { name: "diff-duplicate-refund", hash: "#/diff/duplicate-refund", ready: ".row--divergence" },
  { name: "diff-pagination-stopped-early", hash: "#/diff/pagination-stopped-early", ready: ".row--divergence" },
  { name: "diff-schema-drift", hash: "#/diff/schema-drift", ready: ".row--divergence" },
  { name: "diff-rate-limit-storm", hash: "#/diff/rate-limit-storm", ready: ".row--divergence" },
  { name: "diff-identical-replay", hash: "#/diff/identical-replay", ready: ".hero" },
  { name: "reliability", hash: "#/reliability", ready: ".band-chart" },
  { name: "gate", hash: "#/gate", ready: ".table--changes" },
  { name: "label", hash: "#/label", ready: ".label-layout" },
] as const;

mkdirSync(OUT, { recursive: true });

for (const viewport of VIEWPORTS) {
  for (const theme of THEMES) {
    for (const v of VIEWS) {
      const name = `real-${v.name}-${String(viewport.width)}x${String(viewport.height)}-${theme}`;
      test(name, async ({ page }) => {
        await page.setViewportSize(viewport);
        await page.emulateMedia({ reducedMotion: "reduce" });
        await skipLoadingScreen(page);
        await chooseTheme(page, theme);
        await page.goto(`/${v.hash}`);
        // Only the screenshot matters here; a loaded machine can take a while to render.
        await expect(page.locator(v.ready).first()).toBeVisible({ timeout: 20_000 });
        await expect(page.locator(".state--error")).toHaveCount(0);
        await page.evaluate(() => document.fonts.ready);
        await photograph(page, resolve(OUT, `${name}.png`));
      });
    }
  }
}
