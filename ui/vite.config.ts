import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The site is static: the UI reads site/data/*.json, copied into dist/data at build time.
export default defineConfig({
  plugins: [react()],
  base: "./",
  publicDir: "public",
  build: { outDir: "dist", sourcemap: false, target: "es2022" },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.ts", "src/**/*.test.tsx"],
    setupFiles: ["src/test-setup.ts"],
    coverage: {
      provider: "v8",
      include: ["src/**/*.{ts,tsx}"],
      exclude: ["src/**/*.test.*", "src/generated/**", "src/main.tsx", "src/test-setup.ts"],
      thresholds: { lines: 80, branches: 80, functions: 80, statements: 80 },
      reporter: ["text-summary", "json-summary"],
    },
  },
});
