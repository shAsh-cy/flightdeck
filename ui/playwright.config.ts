import { defineConfig } from "@playwright/test";

// UI_PORT keeps checkouts on one machine from testing each other's builds.
const PORT = process.env.UI_PORT ?? "4173";
const ORIGIN = `http://127.0.0.1:${PORT}`;

// Screenshots of every view and state. The UI is served from dist/ by `vite preview`.
export default defineConfig({
  testDir: "tests/e2e",
  outputDir: "test-results",
  fullyParallel: true,
  // Screenshots of 24 states at 6 viewport and theme pairs; a cold start can be slow.
  timeout: 60_000,
  reporter: "line",
  use: { baseURL: ORIGIN },
  webServer: {
    command: `npx vite preview --host 127.0.0.1 --port ${PORT} --strictPort`,
    url: ORIGIN,
    reuseExistingServer: true,
  },
});
