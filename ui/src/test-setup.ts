// Vitest setup shared by every UI test.
import { cleanup, configure } from "@testing-library/react";
import { afterEach, vi } from "vitest";

// jsdom under a loaded machine can take over a second to settle a fetch and render.
configure({ asyncUtilTimeout: 5000 });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.localStorage.clear();
  window.location.hash = "";
  delete document.documentElement.dataset.theme;
});
