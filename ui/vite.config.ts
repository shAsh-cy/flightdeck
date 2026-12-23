import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import react from "@vitejs/plugin-react";
import type { Plugin } from "vite";
import { defineConfig } from "vitest/config";

const FIXTURES = resolve(import.meta.dirname, "src/test-fixtures");
const PUBLIC_DATA = resolve(import.meta.dirname, "public/data");

/** Short hash of the last commit that changed results/, or null outside a checkout. */
function resultsCommit(): string | null {
  try {
    const out = execFileSync("git", ["log", "-1", "--format=%h", "--", "results/"], {
      cwd: resolve(import.meta.dirname, ".."),
      encoding: "utf8",
      stdio: ["ignore", "pipe", "ignore"],
    }).trim();
    return out === "" ? null : out;
  } catch {
    return null;
  }
}

/**
 * Dev server only (`apply: "serve"`): answers data/ requests from the test fixtures
 * when public/data does not have the file, so `npm run dev` works before any
 * results exist. `vite build` and `vite preview` never see it.
 */
function devFixtures(): Plugin {
  return {
    name: "flightdeck-dev-fixtures",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const path = (req.url ?? "").split("?")[0] ?? "";
        const match = /^\/data\/([\w-]+(?:\/[\w-]+)?\.json)$/.exec(path);
        const file = match?.[1];
        if (file === undefined || existsSync(resolve(PUBLIC_DATA, file)) || !existsSync(resolve(FIXTURES, file))) {
          next();
          return;
        }
        res.setHeader("Content-Type", "application/json");
        res.end(readFileSync(resolve(FIXTURES, file)));
      });
    },
  };
}

// The site is static: the UI reads site/data/*.json, copied into dist/data at build time.
// The default relative base works in any folder. 404.html is served for addresses of any
// depth, so a deployment sets SITE_BASE to its absolute path, for example /flightdeck/.
export default defineConfig({
  plugins: [react(), devFixtures()],
  base: process.env.SITE_BASE ?? "./",
  publicDir: "public",
  define: { __RESULTS_COMMIT__: JSON.stringify(resultsCommit()) },
  build: {
    outDir: "dist",
    sourcemap: false,
    target: "es2022",
    rolldownOptions: { input: [resolve(import.meta.dirname, "index.html"), resolve(import.meta.dirname, "404.html")] },
  },
  test: {
    environment: "jsdom",
    // Styles are not loaded in unit tests, except the tokens that one test compares.
    css: { include: /tokens\.css/ },
    include: ["src/**/*.test.ts", "src/**/*.test.tsx"],
    setupFiles: ["src/test-setup.ts"],
    // The default 5 s per test times out on a shared machine under load.
    testTimeout: 30_000,
    coverage: {
      provider: "v8",
      include: ["src/**/*.{ts,tsx}"],
      exclude: ["src/**/*.test.*", "src/generated/**", "src/main.tsx", "src/notFound.tsx", "src/test-setup.ts", "src/test-utils.ts", "src/test-fixtures/**", "src/env.d.ts"],
      thresholds: { lines: 85, branches: 85, functions: 85, statements: 85 },
      reporter: ["text-summary", "json-summary"],
    },
  },
});
