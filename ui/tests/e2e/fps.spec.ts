// Frame rate of the four animated moments, on the data the build ships, at 1366 by 768:
// with the processor slowed four times, and without. The figures are written with the
// load of the machine, because they depend on it. Run alone, with one worker: `make ui-fps`.
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { availableParallelism, loadavg } from "node:os";
import { dirname, resolve } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { skipLoadingScreen } from "./fixtures";

const REPO = resolve(import.meta.dirname, "../../..");
const SRC = resolve(REPO, "ui/src");
// Kept as a result only by `make ui-fps`; a gate run leaves results/ alone.
const OUT = resolve(REPO, process.env.UPDATE_FPS === "1" ? "results/ui-fps.json" : "ui/test-results/ui-fps.json");
const THROTTLE = 4;
const MIN_P5_THROTTLED = 24;
const MIN_MEDIAN = 50;
/** Longer than any single animation, so each sample holds a whole one and the frames after it. */
const SAMPLE_MS = 1800;

interface Segment {
  name: string;
  /** The value of data-fps on the element that is measured. */
  marker?: string;
  run: (page: Page) => Promise<number[]>;
}

interface Figures {
  frames: number;
  median_fps: number;
  p5_fps: number;
  min_fps: number;
}

/** Frame intervals from now for the given time. */
function sample(page: Page, duration: number): Promise<number[]> {
  return page.evaluate(
    (ms) =>
      new Promise<number[]>((done) => {
        const intervals: number[] = [];
        let first = 0;
        let last = 0;
        const tick = (now: number) => {
          if (last === 0) first = now;
          else intervals.push(now - last);
          last = now;
          if (now - first < ms) requestAnimationFrame(tick);
          else done(intervals);
        };
        requestAnimationFrame(tick);
      }),
    duration,
  );
}

/** Frame intervals while an element matching the selector is in the page, from its first frame. */
async function samplePresence(page: Page, selector: string, open: () => Promise<unknown>): Promise<number[]> {
  await page.addInitScript((target) => {
    const w = window as unknown as { intervals: number[]; finished: boolean };
    w.intervals = [];
    w.finished = false;
    let last = 0;
    const tick = (now: number) => {
      const present = document.querySelector(target) !== null;
      if (present && last !== 0) w.intervals.push(now - last);
      if (present) last = now;
      else if (last !== 0) w.finished = true;
      if (!w.finished) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }, selector);
  await open();
  await page.waitForFunction(() => (window as unknown as { finished: boolean }).finished);
  return page.evaluate(() => (window as unknown as { intervals: number[] }).intervals);
}

const SEGMENTS: Segment[] = [
  { name: "loading_screen", run: (page) => samplePresence(page, ".power-on", () => page.goto("/", { waitUntil: "commit" })) },
  {
    name: "hero_reveal",
    run: async (page) => {
      await skipLoadingScreen(page);
      await page.goto("/", { waitUntil: "commit" });
      await page.locator(".hero").waitFor();
      return sample(page, SAMPLE_MS);
    },
  },
  {
    name: "particle_formation",
    marker: "particles",
    run: async (page) => {
      await skipLoadingScreen(page);
      await page.goto("/");
      await page.locator('[data-fps="particles"]').scrollIntoViewIfNeeded();
      return sample(page, SAMPLE_MS);
    },
  },
  {
    name: "flap_board",
    marker: "board",
    run: async (page) => {
      await skipLoadingScreen(page);
      await page.goto("/#/gate", { waitUntil: "commit" });
      await page.locator('[data-fps="board"]').scrollIntoViewIfNeeded();
      return sample(page, SAMPLE_MS);
    },
  },
];

/** The value below which the given share of a sorted list lies. */
function quantile(sorted: readonly number[], share: number): number {
  return sorted[Math.min(sorted.length - 1, Math.floor(share * sorted.length))] ?? 0;
}

function figures(intervals: readonly number[]): Figures {
  const rates = intervals.map((ms) => 1000 / ms).sort((a, b) => a - b);
  const round = (value: number) => Math.round(value * 10) / 10;
  return { frames: rates.length, median_fps: round(quantile(rates, 0.5)), p5_fps: round(quantile(rates, 0.05)), min_fps: round(rates[0] ?? 0) };
}

function record(segment: string, mode: string, measured: Figures): void {
  const previous = existsSync(OUT) ? (JSON.parse(readFileSync(OUT, "utf8")) as { segments?: Record<string, object> }) : {};
  const commit = execFileSync("git", ["rev-parse", "HEAD"], { cwd: REPO, encoding: "utf8" }).trim();
  const entry = { ...measured, commit, load_average: loadavg(), logical_cpus: availableParallelism() };
  const segments = { ...previous.segments, [segment]: { ...previous.segments?.[segment], [mode]: entry } };
  const report = {
    command: "make ui-fps",
    viewport: "1366x768",
    cpu_throttling: THROTTLE,
    limits: { throttled_p5_fps: MIN_P5_THROTTLED, unthrottled_median_fps: MIN_MEDIAN },
    segments,
  };
  mkdirSync(dirname(OUT), { recursive: true });
  writeFileSync(OUT, `${JSON.stringify(report, null, 2)}\n`);
}

/** True when a component of the site carries the marker: then a missing element is a failure, not a skip. */
function inSource(marker: string): boolean {
  return readdirSync(SRC, { recursive: true, encoding: "utf8" })
    .filter((file) => file.endsWith(".tsx") && !file.endsWith(".test.tsx"))
    .some((file) => readFileSync(resolve(SRC, file), "utf8").includes(`data-fps="${marker}"`));
}

// One after another, in one worker: two samples at once would measure each other.
test.describe.configure({ mode: "default" });

for (const segment of SEGMENTS) {
  for (const mode of ["throttled", "unthrottled"] as const) {
    test(`${segment.name}, ${mode}`, async ({ page }) => {
      test.skip(segment.marker !== undefined && !inSource(segment.marker), `no component carries data-fps="${segment.marker ?? ""}"`);
      await page.setViewportSize({ width: 1366, height: 768 });
      if (mode === "throttled") {
        const session = await page.context().newCDPSession(page);
        await session.send("Emulation.setCPUThrottlingRate", { rate: THROTTLE });
      }
      const measured = figures(await segment.run(page));
      record(segment.name, mode, measured);
      expect(measured.frames).toBeGreaterThan(10);
      if (mode === "throttled") expect(measured.p5_fps).toBeGreaterThanOrEqual(MIN_P5_THROTTLED);
      else expect(measured.median_fps).toBeGreaterThanOrEqual(MIN_MEDIAN);
    });
  }
}
