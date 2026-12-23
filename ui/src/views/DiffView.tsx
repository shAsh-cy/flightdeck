import type { GateReport } from "../generated/results";
import { ErrorPanel, LoadingPanel, StatePanel } from "../components/StatePanel";
import { hrefFor } from "../lib/routing";
import { checkGate, checkScenario, checkScenarioIndex } from "../lib/schemas";
import { useResource, type Resource } from "../lib/useResource";
import { ScenarioDiff } from "./diff/ScenarioDiff";
import { ScenarioSwitcher } from "./diff/ScenarioSwitcher";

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
  const [gate] = useResource("data/gate.json", checkGate);
  if (index.status === "loading") return <><Heading /><LoadingPanel what="scenarios" /></>;
  if (index.status === "error") return <><Heading /><ErrorPanel what="the scenario index" error={index.error} retry={retry} regenerate={regenerate} /></>;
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
  const entry = entries.find((e) => e.id === id);
  return (
    <div className="diff-view">
      <ScenarioSwitcher entries={entries} current={id} />
      {entry !== undefined ? (
        <ScenarioLoader key={id} id={id} curated={entry.curated !== false} notice={notice} regenerate={regenerate} gate={gate} />
      ) : (
        <><Heading /><StatePanel kind="empty" title={`No scenario named "${id}"`} action={<a href={hrefFor("diff", first.id)}>Open {first.title}</a>} /></>
      )}
    </div>
  );
}

interface LoaderProps {
  id: string;
  curated: boolean;
  notice: string;
  regenerate: string;
  gate: Resource<GateReport>;
}

function ScenarioLoader({ id, curated, notice, regenerate, gate }: LoaderProps) {
  const [resource, retry] = useResource(`data/scenarios/${encodeURIComponent(id)}.json`, checkScenario);
  if (resource.status === "loading") return <><Heading /><LoadingPanel what="the scenario" /></>;
  if (resource.status === "error") return <><Heading /><ErrorPanel what="the scenario" error={resource.error} retry={retry} regenerate={regenerate} /></>;
  return <ScenarioDiff scenario={resource.data} curated={curated} notice={notice} gate={gate} />;
}
