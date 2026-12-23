import { readItem, writeItem } from "./storage";

export type Theme = "light" | "dark";

/** Night, whatever the system setting is: the design is a dark cockpit first. */
export const DEFAULT_THEME: Theme = "dark";

const STORAGE_KEY = "flightdeck.theme";

export function storedTheme(): Theme | null {
  const read = readItem(STORAGE_KEY);
  if (!read.ok) return null;
  return read.value === "light" || read.value === "dark" ? read.value : null;
}

/** Sets the theme on <html>, where tokens.css reads it, and the browser's own bar colour. */
export function applyTheme(theme: Theme): void {
  const root = document.documentElement;
  root.dataset.theme = theme;
  const colour = getComputedStyle(root).getPropertyValue("--theme-color").trim();
  if (colour !== "") document.querySelector('meta[name="theme-color"]')?.setAttribute("content", colour);
}

/** The theme in force now, also when storage is unreadable. */
export function currentTheme(): Theme {
  return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}

export function saveTheme(theme: Theme): void {
  writeItem(STORAGE_KEY, theme);
  applyTheme(theme);
}

export function prefersReducedMotion(): boolean {
  return typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}
