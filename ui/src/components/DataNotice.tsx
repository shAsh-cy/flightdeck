import type { SiteMeta } from "../generated/results";
import type { LoadError } from "../lib/load";
import { staleness, SUPPORTED_SCHEMA_VERSION } from "../lib/stale";
import { CommandLine } from "./CommandLine";
import { Icon } from "./Icon";

function StaleBanner({ meta, resultsCommit }: { meta: SiteMeta; resultsCommit: string | null }) {
  const state = staleness(meta, resultsCommit);
  if (!state.stale) return null;
  const why =
    state.reason === "schema"
      ? `It was written with results schema version ${String(state.found)}; this site reads version ${String(SUPPORTED_SCHEMA_VERSION)}.`
      : `Results changed in commit ${state.latest} after it was generated.`;
  return (
    <div className="banner banner--warn" role="status">
      <Icon name="alert" />
      <div>
        <p className="banner__title">Stale data</p>
        <p>
          The data on this site was generated from commit <span className="mono">{meta.data_commit}</span>. {why} Numbers may not match the
          current code.
        </p>
        <CommandLine command={meta.command} label="Regenerate" />
      </div>
    </div>
  );
}

interface DataNoticeProps {
  meta: SiteMeta | null;
  error: LoadError | null;
  resultsCommit: string | null;
}

/** Site-wide notices about the data itself: stale, or its metadata missing. */
export function DataNotice({ meta, error, resultsCommit }: DataNoticeProps) {
  if (error !== null) {
    return (
      <div className="banner banner--bad" role="alert">
        <Icon name="alert" />
        <p>
          Could not load the site metadata (<code>{error.url}</code>: {error.message}). Data provenance is unknown.
        </p>
      </div>
    );
  }
  return meta === null ? null : <StaleBanner meta={meta} resultsCommit={resultsCommit} />;
}
