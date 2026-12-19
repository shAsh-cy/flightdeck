import type { SiteMeta } from "../generated/results";

/** The results schema version this UI was written against. */
export const SUPPORTED_SCHEMA_VERSION = 1;

export type Staleness =
  | { stale: false }
  | { stale: true; reason: "schema"; found: number }
  | { stale: true; reason: "commit"; latest: string };

function sameCommit(a: string, b: string): boolean {
  const n = Math.min(a.length, b.length);
  return n >= 7 && a.slice(0, n) === b.slice(0, n);
}

/**
 * Data is stale when it was generated for another schema version, or when the build
 * knows a newer commit changed results/ than the one the data was generated from.
 */
export function staleness(meta: SiteMeta, resultsCommit: string | null): Staleness {
  if (meta.schema_version !== SUPPORTED_SCHEMA_VERSION) return { stale: true, reason: "schema", found: meta.schema_version };
  if (resultsCommit !== null && resultsCommit !== "" && !sameCommit(meta.data_commit, resultsCommit)) {
    return { stale: true, reason: "commit", latest: resultsCommit };
  }
  return { stale: false };
}
