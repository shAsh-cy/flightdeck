import type { ScenarioIndexEntry } from "../generated/results";
import { ErrorPanel, LoadingPanel, StatePanel } from "../components/StatePanel";
import { Tabs } from "../components/Tabs";
import { hrefFor } from "../lib/routing";
import { checkScenario, checkScenarioIndex } from "../lib/schemas";
import { useResource } from "../lib/useResource";
import { ScenarioDiff } from "./diff/ScenarioDiff";

interface DiffViewProps {
  scenario: string | null;
  notice: string;
  regenerate: string;
}

function Heading() {
  return <h1 className="view-title">Baseline against candidate</h1>;
}

/** Landing view: resolves the scenario from the index, then loads it. */
export function DiffView({ scenario, notice, regenerate }: DiffViewProps) {
  const [index, retry] = useResource("data/scenarios/index.json", checkScenarioIndex);
  if (index.status === "loading") return <><Heading /><LoadingPanel what="scenarios" /></>;
  if (index.status === "error") return <><Heading /><ErrorPanel what="scenario index" error={index.error} retry={retry} regenerate={regenerate} /></>;
  const entries = index.data;
  const first = entries[0];
  if (first === undefined) {
    return (
      <>
        <Heading />
        <StatePanel kind="empty" title="No scenarios yet" command={regenerate} commandLabel="Generate">
          <p>The report has not produced any curated scenarios.</p>
        </StatePanel>
      </>
    );
  }
  const id = scenario ?? first.id;
  return (
    <div className="diff-view">
      <ScenarioSwitcher entries={entries} current={id} />
      {entries.some((e) => e.id === id) ? (
        <ScenarioLoader key={id} id={id} notice={notice} regenerate={regenerate} />
      ) : (
        <><Heading /><StatePanel kind="empty" title={`No scenario named "${id}"`} action={<a href={hrefFor("diff", first.id)}>Open {first.title}</a>} /></>
      )}
    </div>
  );
}

function ScenarioSwitcher({ entries, current }: { entries: readonly ScenarioIndexEntry[]; current: string }) {
  // The curated scenarios, and the open one when it was reached from a gate row.
  const shown = entries.filter((e) => e.curated !== false || e.id === current);
  const items = shown.map((e) => ({ id: e.id, label: e.title, href: hrefFor("diff", e.id) }));
  return (
    <div className="switcher">
      <span className="switcher__label" id="switcher-label">Scenario</span>
      <Tabs label="Scenarios" items={items} current={current} size="small" />
    </div>
  );
}

function ScenarioLoader({ id, notice, regenerate }: { id: string; notice: string; regenerate: string }) {
  const [resource, retry] = useResource(`data/scenarios/${encodeURIComponent(id)}.json`, checkScenario);
  if (resource.status === "loading") return <><Heading /><LoadingPanel what="the scenario" /></>;
  if (resource.status === "error") return <><Heading /><ErrorPanel what="scenario" error={resource.error} retry={retry} regenerate={regenerate} /></>;
  return <ScenarioDiff scenario={resource.data} notice={notice} />;
}
