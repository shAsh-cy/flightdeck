import { defineConfig } from "@playwright/test";

// Screenshots of every view and state. The UI is served from dist/ by `vite preview`.
export default defineConfig({
  testDir: "tests/e2e",
  outputDir: "test-results",
  fullyParallel: true,
  // Screenshots of 24 states at 6 viewport and theme pairs; a cold start can be slow.
  timeout: 60_000,
  reporter: "line",
  use: { baseURL: "http://127.0.0.1:4173" },
  webServer: {
    command: "npx vite preview --host 127.0.0.1 --port 4173 --strictPort",
    url: "http://127.0.0.1:4173",
    reuseExistingServer: true,
  },
});
