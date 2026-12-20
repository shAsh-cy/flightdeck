import { useEffect, useRef } from "react";
import type { SiteMeta } from "./generated/results";
import { DataNotice } from "./components/DataNotice";
import { EvidenceStrip } from "./components/EvidenceStrip";
import { StatePanel } from "./components/StatePanel";
import { Tabs } from "./components/Tabs";
import { ThemeToggle } from "./components/ThemeToggle";
import { hrefFor, useRoute, type Route } from "./lib/routing";
import { checkEvidence, checkMeta } from "./lib/schemas";
import { useResource } from "./lib/useResource";
import { DiffView } from "./views/DiffView";
import { GateView } from "./views/GateView";
import { LabelView } from "./views/LabelView";
import { ReliabilityView } from "./views/ReliabilityView";

const NAV = [
  { id: "diff", label: "Diff", href: hrefFor("diff") },
  { id: "reliability", label: "Reliability", href: hrefFor("reliability") },
  { id: "gate", label: "Gate", href: hrefFor("gate") },
  { id: "label", label: "Label", href: hrefFor("label") },
] as const;

export const SIMULATED_NOTICE = "simulated model, not a measurement of any LLM";
const DEFAULT_COMMAND = "flightdeck report";

function View({ route, meta }: { route: Route; meta: SiteMeta | null }) {
  const notice = meta?.simulated_notice ?? SIMULATED_NOTICE;
  const regenerate = meta?.command ?? DEFAULT_COMMAND;
  switch (route.view) {
    case "diff":
      return <DiffView scenario={route.scenario} notice={notice} regenerate={regenerate} />;
    case "reliability":
      return <ReliabilityView notice={notice} regenerate={regenerate} />;
    case "gate":
      return <GateView notice={notice} regenerate={regenerate} />;
    case "label":
      return <LabelView notice={notice} regenerate={regenerate} />;
    default:
      return (
        <>
          <h1 className="view-title">Page not found</h1>
          <StatePanel kind="empty" title={`Nothing at "${route.path}"`} action={<a href={hrefFor("diff")}>Go to the diff</a>} />
        </>
      );
  }
}

/** Moves focus to the main region when the view changes, not on first load. */
function useFocusOnViewChange(view: string) {
  const ref = useRef<HTMLElement>(null);
  const previous = useRef(view);
  useEffect(() => {
    if (previous.current === view) return;
    previous.current = view;
    ref.current?.focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }, [view]);
  return ref;
}

function Header({ current }: { current: string }) {
  const skip = () => document.getElementById("main")?.focus();
  return (
    <header className="site-header">
      <button type="button" className="skip-link" onClick={skip}>Skip to content</button>
      <a className="brand" href={hrefFor("diff")}>
        <span className="brand__name">Flightdeck</span>
        <span className="brand__tag">Regression gate for tool-using LLM agents</span>
      </a>
      <Tabs label="Views" items={NAV} current={current} />
      <ThemeToggle />
    </header>
  );
}

export function App({ resultsCommit = null }: { resultsCommit?: string | null }) {
  const route = useRoute();
  const [meta] = useResource("data/meta.json", checkMeta);
  const [evidence, retryEvidence] = useResource("data/evidence.json", checkEvidence);
  const mainRef = useFocusOnViewChange(route.view);
  const metaData = meta.status === "ready" ? meta.data : null;
  return (
    <div className="app">
      <Header current={route.view} />
      <main id="main" className={`main main--${route.view}`} ref={mainRef} tabIndex={-1}>
        <DataNotice meta={metaData} error={meta.status === "error" ? meta.error : null} resultsCommit={resultsCommit} />
        <View route={route} meta={metaData} />
      </main>
      <EvidenceStrip resource={evidence} retry={retryEvidence} notice={metaData?.simulated_notice ?? null} />
      <footer className="site-footer">
        <p>
          {metaData === null ? "Data provenance unknown." : <>Data generated from commit <span className="mono">{metaData.data_commit}</span> by <code>{metaData.command}</code>.</>}{" "}
          Every number on this site is produced by a command in the repository.
        </p>
      </footer>
    </div>
  );
}
