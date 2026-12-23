import { describe, expect, it, vi } from "vitest";
import { applyTheme, currentTheme, DEFAULT_THEME, prefersReducedMotion, saveTheme, storedTheme } from "./theme";

describe("theme", () => {
  it("stores and applies a chosen theme", () => {
    expect(storedTheme()).toBeNull();
    saveTheme("light");
    expect(storedTheme()).toBe("light");
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(currentTheme()).toBe("light");
  });

  it("is night by default, whatever the system prefers", () => {
    vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: false })));
    expect(DEFAULT_THEME).toBe("dark");
    expect(currentTheme()).toBe("dark");
  });

  it("ignores unknown stored values and unreadable storage", () => {
    window.localStorage.setItem("flightdeck.theme", "sepia");
    expect(storedTheme()).toBeNull();
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("denied");
    });
    expect(storedTheme()).toBeNull();
  });

  it("gives the browser bar the colour of the theme", () => {
    const meta = document.createElement("meta");
    meta.name = "theme-color";
    document.head.append(meta);
    document.documentElement.style.setProperty("--theme-color", " #cfe4f7 ");
    applyTheme("light");
    expect(meta.content).toBe("#cfe4f7");
    document.documentElement.style.removeProperty("--theme-color");
    applyTheme("dark");
    expect(meta.content).toBe("#cfe4f7");
    meta.remove();
  });

  it("reads the reduced motion setting", () => {
    expect(prefersReducedMotion()).toBe(false);
    vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true })));
    expect(prefersReducedMotion()).toBe(true);
  });
});
