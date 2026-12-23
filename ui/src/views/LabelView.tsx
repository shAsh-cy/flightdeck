import { SimulatedNotice } from "../components/SimulatedNotice";
import { ErrorPanel, LoadingPanel, StatePanel } from "../components/StatePanel";
import { checkLabels } from "../lib/schemas";
import { useResource } from "../lib/useResource";
import { LabelWorkspace } from "./label/LabelWorkspace";

function Header() {
  return (
    <header className="view-head">
      <h1 className="view-title">Label trajectories</h1>
      <p className="view-lede">
        An owner tool for experiment E7: label one trajectory at a time, then export the labels to compute judge agreement. Labels stay in this
        browser until exported.
      </p>
    </header>
  );
}

export function LabelView({ notice, regenerate }: { notice: string; regenerate: string }) {
  const [resource, retry] = useResource("data/labels.json", checkLabels);
  if (resource.status === "loading") return <><Header /><LoadingPanel what="trajectories to label" /></>;
  if (resource.status === "error") return <><Header /><ErrorPanel what="the labelling set" error={resource.error} retry={retry} regenerate={regenerate} /></>;
  if (resource.data.items.length === 0 || resource.data.label_values.length === 0) {
    return (
      <>
        <Header />
        <StatePanel kind="empty" title="No trajectories to label" command={regenerate} commandLabel="Generate">
          <p>The report has not exported any trajectories for labelling.</p>
        </StatePanel>
      </>
    );
  }
  const simulated = resource.data.items.some((item) => item.trajectory.simulated);
  return (
    <>
      <Header />
      {simulated && <SimulatedNotice notice={`These trajectories are from the ${notice}.`} />}
      <LabelWorkspace set={resource.data} />
    </>
  );
}
