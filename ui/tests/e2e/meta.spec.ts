// What a browser tab, a search engine and a link preview see: tags, favicon, preview
// image, and the page served for addresses that do not exist.
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { extname, join, resolve } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { skipLoadingScreen } from "./fixtures";

const UI = resolve(import.meta.dirname, "../..");
const OG_IMAGE = resolve(UI, "public/og.png");
const SITE = "https://shash-cy.github.io/flightdeck/";
const TYPES: Record<string, string> = {
  ".html": "text/html",
  ".js": "text/javascript",
  ".css": "text/css",
  ".svg": "image/svg+xml",
  ".woff2": "font/woff2",
};

test("the page describes itself", async ({ page }) => {
  await skipLoadingScreen(page);
  await page.goto("/");
  await expect(page).toHaveTitle("Flightdeck: regression gate for tool-using LLM agents");
  const meta = (key: string) => page.locator(`meta[name="${key}"], meta[property="${key}"]`).getAttribute("content");
  expect(await meta("description")).toMatch(/trajectories of tool-using LLM agents/);
  await expect(page.locator('link[rel="canonical"]')).toHaveAttribute("href", SITE);
  expect(await meta("og:url")).toBe(SITE);
  expect(await meta("og:image")).toBe(`${SITE}og.png`);
  expect(await meta("twitter:image")).toBe(`${SITE}og.png`);
  expect(await meta("twitter:card")).toBe("summary_large_image");
  for (const key of ["og:title", "og:description", "og:image:alt", "twitter:title", "twitter:description"]) {
    expect(await meta(key), key).not.toBe("");
  }
  expect(await meta("theme-color")).toBe("#050b18");
});

test("the content security policy stays strict", () => {
  for (const file of ["index.html", "404.html"]) {
    const html = readFileSync(resolve(UI, "dist", file), "utf8");
    const policy = /Content-Security-Policy"\s+content="([^"]+)"/.exec(html)?.[1];
    expect(policy, file).toBe(
      "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'",
    );
  }
});

test("the favicon is an SVG that draws", async ({ page, request }) => {
  await page.goto("/");
  const href = await page.locator('link[rel="icon"]').getAttribute("href");
  const url = new URL(href ?? "", page.url()).href;
  const response = await request.get(url);
  expect(response.headers()["content-type"]).toContain("image/svg+xml");
  const width = await page.evaluate(async (src) => {
    const image = new Image();
    image.src = src;
    await image.decode();
    return image.width;
  }, url);
  expect(width).toBeGreaterThan(0);
});

/** Width and height from the header of a PNG file. */
function pngSize(file: string): { width: number; height: number } {
  const head = readFileSync(file).subarray(0, 24);
  expect(head.subarray(1, 4).toString("latin1")).toBe("PNG");
  return { width: head.readUInt32BE(16), height: head.readUInt32BE(20) };
}

/** UPDATE_OG=1 takes the picture again; build the site after it so dist/ ships the new one. */
test("the preview image is 1200 by 630", async ({ page }) => {
  if (process.env.UPDATE_OG === "1") {
    await page.setViewportSize({ width: 1200, height: 630 });
    await page.goto("/#/og");
    await expect(page.locator(".og[data-ready]")).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    await page.screenshot({ path: OG_IMAGE, animations: "disabled" });
  }
  expect(pngSize(OG_IMAGE)).toEqual({ width: 1200, height: 630 });
});

test("the preview page is not in the navigation", async ({ page }) => {
  await skipLoadingScreen(page);
  await page.goto("/");
  await expect(page.getByRole("navigation", { name: "Views" }).getByRole("link")).toHaveCount(4);
  await expect(page.locator('a[href="#/og"]')).toHaveCount(0);
});

test.describe("404.html under a sub-path", () => {
  let dist: string;

  // One worker, one build: two builds of one project at a time refuse to run.
  test.describe.configure({ mode: "default" });

  test.beforeAll(() => {
    dist = mkdtempSync(join(tmpdir(), "flightdeck-404-"));
    execFileSync("npx", ["vite", "build", "--outDir", dist, "--emptyOutDir", "--logLevel", "error"], {
      cwd: UI,
      env: { ...process.env, SITE_BASE: "/flightdeck/" },
    });
  });

  test.afterAll(() => {
    rmSync(dist, { recursive: true, force: true });
  });

  /** Answers as a static host does: the file, or 404.html with status 404. */
  async function hostStatically(page: Page): Promise<void> {
    await page.route("**/*", async (route) => {
      const path = new URL(route.request().url()).pathname;
      const inside = path.startsWith("/flightdeck/") ? join(dist, path.slice("/flightdeck/".length)) : "";
      const wanted = path === "/flightdeck/" ? join(dist, "index.html") : inside;
      const found = wanted !== "" && existsSync(wanted) && statSync(wanted).isFile();
      const file = found ? wanted : join(dist, "404.html");
      await route.fulfill({ status: found ? 200 : 404, contentType: TYPES[extname(file)] ?? "application/octet-stream", body: readFileSync(file) });
    });
  }

  for (const path of ["/flightdeck/gone", "/flightdeck/some/deeper/address/"]) {
    test(`works at ${path}`, async ({ page }) => {
      await hostStatically(page);
      const response = await page.goto(path);
      expect(response?.status()).toBe(404);
      await expect(page).toHaveTitle(/Off the flight plan/);
      await expect(page.getByRole("heading", { level: 1, name: "Off the flight plan" })).toBeVisible();
      await expect(page.getByText(path, { exact: true })).toBeVisible();
      await page.evaluate(() => document.fonts.ready);
      expect(await page.evaluate(() => document.fonts.check('700 16px "B612"'))).toBe(true);
      await page.getByRole("link", { name: "Return to base" }).click();
      await expect(page).toHaveURL(/\/flightdeck\/$/);
      await expect(page.locator(".app, .power-on").first()).toBeVisible();
    });
  }
});
