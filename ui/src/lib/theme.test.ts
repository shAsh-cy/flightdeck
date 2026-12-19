import { renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { applyTheme, prefersReducedMotion, saveTheme, storedTheme, useSystemTheme } from "./theme";

function stubMatchMedia(matches: boolean) {
  const listeners: (() => void)[] = [];
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches, addEventListener: (_: string, f: () => void) => listeners.push(f), removeEventListener: vi.fn() })),
  );
  return listeners;
}

describe("theme", () => {
  it("stores and applies an explicit theme", () => {
    expect(storedTheme()).toBeNull();
    saveTheme("dark");
    expect(storedTheme()).toBe("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
    applyTheme(null);
    expect(document.documentElement.dataset.theme).toBeUndefined();
  });

  it("ignores unknown stored values and unreadable storage", () => {
    window.localStorage.setItem("flightdeck.theme", "sepia");
    expect(storedTheme()).toBeNull();
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("denied");
    });
    expect(storedTheme()).toBeNull();
  });

  it("follows the system setting when matchMedia exists", () => {
    expect(renderHook(() => useSystemTheme()).result.current).toBe("light");
    expect(prefersReducedMotion()).toBe(false);
    stubMatchMedia(true);
    expect(renderHook(() => useSystemTheme()).result.current).toBe("dark");
    expect(prefersReducedMotion()).toBe(true);
  });
});
