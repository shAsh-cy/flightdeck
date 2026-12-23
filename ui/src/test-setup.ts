// Vitest setup shared by every UI test.
import { cleanup, configure, getConfig } from "@testing-library/react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { afterEach, vi } from "vitest";

// jsdom under a loaded machine can take over a second to settle a fetch and render.
configure({ asyncUtilTimeout: 5000 });

/**
 * An element can be in the page a moment before the effects of its render have run, and on a
 * loaded machine a test that found it could press a key before the listener was there. React
 * runs all pending effects before it renders anything, so after every find and wait an empty
 * root of its own is rendered.
 */
const library = getConfig();
const scratch = createRoot(document.createElement("div"));
let turn = 0;
configure({
  asyncWrapper: (callback) =>
    library.asyncWrapper(async () => {
      const result: unknown = await callback();
      turn += 1;
      flushSync(() => { scratch.render(String(turn)); });
      return result;
    }),
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.localStorage.clear();
  window.location.hash = "";
  delete document.documentElement.dataset.theme;
});
