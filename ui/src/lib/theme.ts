import { useSyncExternalStore } from "react";
import { readItem, writeItem } from "./storage";

export type Theme = "light" | "dark";

const STORAGE_KEY = "flightdeck.theme";
const DARK_QUERY = "(prefers-color-scheme: dark)";

export function storedTheme(): Theme | null {
  const read = readItem(STORAGE_KEY);
  if (!read.ok) return null;
  return read.value === "light" || read.value === "dark" ? read.value : null;
}

/** Sets the explicit theme on <html>; tokens.css reads it. Null follows the system. */
export function applyTheme(theme: Theme | null): void {
  if (theme === null) delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
}

export function saveTheme(theme: Theme): void {
  writeItem(STORAGE_KEY, theme);
  applyTheme(theme);
}

function darkQuery(): MediaQueryList | null {
  return typeof window.matchMedia === "function" ? window.matchMedia(DARK_QUERY) : null;
}

function subscribe(onChange: () => void): () => void {
  const query = darkQuery();
  query?.addEventListener("change", onChange);
  return () => query?.removeEventListener("change", onChange);
}

function systemIsDark(): boolean {
  return darkQuery()?.matches ?? false;
}

export function useSystemTheme(): Theme {
  return useSyncExternalStore(subscribe, systemIsDark) ? "dark" : "light";
}

export function prefersReducedMotion(): boolean {
  return typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}
