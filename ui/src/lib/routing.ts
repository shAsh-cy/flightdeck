import { useSyncExternalStore } from "react";

export type ViewName = "diff" | "reliability" | "gate" | "label";

export type Route =
  | { view: "diff"; scenario: string | null }
  | { view: "reliability" }
  | { view: "gate" }
  | { view: "label" }
  | { view: "unknown"; path: string };

function decode(part: string | undefined): string | null {
  if (part === undefined || part === "") return null;
  try {
    return decodeURIComponent(part);
  } catch {
    return part;
  }
}

/** Parses "#/diff/<scenario>", "#/reliability", "#/gate" or "#/label". Empty means the landing view. */
export function parseHash(hash: string): Route {
  const path = hash.replace(/^#\/?/, "");
  const [head = "", second, ...rest] = path.split("/");
  if (rest.length > 0) return { view: "unknown", path };
  if (head === "" || head === "diff") return { view: "diff", scenario: decode(second) };
  if (second !== undefined && second !== "") return { view: "unknown", path };
  if (head === "reliability" || head === "gate" || head === "label") return { view: head };
  return { view: "unknown", path };
}

export function hrefFor(view: ViewName, scenario?: string): string {
  if (view === "diff" && scenario !== undefined) return `#/diff/${encodeURIComponent(scenario)}`;
  return `#/${view}`;
}

function subscribe(onChange: () => void): () => void {
  window.addEventListener("hashchange", onChange);
  return () => {
    window.removeEventListener("hashchange", onChange);
  };
}

function currentHash(): string {
  return window.location.hash;
}

/** The current route. Back and forward work because every navigation is a hash change. */
export function useRoute(): Route {
  return parseHash(useSyncExternalStore(subscribe, currentHash));
}
