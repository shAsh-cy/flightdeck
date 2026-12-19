import type { GateReport } from "../generated/results";
import { CommandLine } from "../components/CommandLine";
import { ErrorPanel, LoadingPanel, StatePanel } from "../components/StatePanel";
import { percent } from "../lib/format";
import { checkGate } from "../lib/schemas";
import { useResource } from "../lib/useResource";
import { ChangeTable } from "./gate/ChangeTable";
import { groupChanges } from "./gate/rows";
import { StrategyTable } from "./gate/StrategyTable";
import { SimulatedNotice } from "../components/SimulatedNotice";

interface ViewProps {
  notice: string;
  regenerate: string;
}

function Header() {
  return (
    <header className="view-head">
      <h1 className="view-title">Does the gate catch injected regressions without flagging harmless changes?</h1>
      <p className="view-lede">
        Each mutant breaks one harness behaviour; each null change should change nothing. Three strategies decide on the same changes.
      </p>
    </header>
  );
}

export function GateView({ notice, regenerate }: ViewProps) {
  const [resource, retry] = useResource("data/gate.json", checkGate);
  if (resource.status === "loading") return <><Header /><LoadingPanel what="gate results" /></>;
  if (resource.status === "error") return <><Header /><ErrorPanel what="gate" error={resource.error} retry={retry} regenerate={regenerate} /></>;
  const report = resource.data;
  if (report.status === "not_run" || report.rows.length === 0) {
    return (
      <>
        <Header />
        <StatePanel kind="not-run" title="Mutant suite not run" command={report.command} commandLabel="Run it">
          <p>No mutant or null change has been evaluated yet.</p>
        </StatePanel>
      </>
    );
  }
  return <><Header /><GateBody report={report} notice={notice} /></>;
}

function GateBody({ report, notice }: { report: GateReport; notice: string }) {
  const mutants = groupChanges(report.rows, "mutant");
  const nulls = groupChanges(report.rows, "null");
  return (
    <>
      <p className="params">
        Tier {report.tier}. alpha {report.alpha}, beta {report.beta}, minimum detectable effect {percent(report.min_effect)}, budget{" "}
        {report.budget_trials} candidate trials per gate run. Safety outcomes are gated with zero tolerance.
      </p>
      {report.status === "smoke" && (
        <StatePanel kind="notice" title="Smoke run: a pipeline check, not a result">
          <p>These decisions show the gate runs end to end. They are not reported as results.</p>
        </StatePanel>
      )}
      {report.simulated && <SimulatedNotice notice={notice} />}
      <CommandLine command={report.command} label="Reproduce" />
      <section className="section" aria-labelledby="strategies-title">
        <h2 id="strategies-title" className="section__title">Three strategies</h2>
        <StrategyTable strategies={report.strategies} simulated={report.simulated} />
      </section>
      <section className="section" aria-labelledby="mutants-title">
        <h2 id="mutants-title" className="section__title">Mutants: should be detected</h2>
        {mutants.length > 0 ? <ChangeTable caption="Mutants, decision, trials and tokens per strategy" groups={mutants} /> : <p className="muted">No mutants in this report.</p>}
      </section>
      <section className="section" aria-labelledby="nulls-title">
        <h2 id="nulls-title" className="section__title">Null changes: should pass</h2>
        {nulls.length > 0 ? <ChangeTable caption="Null changes, decision, trials and tokens per strategy" groups={nulls} /> : <p className="muted">No null changes in this report.</p>}
      </section>
    </>
  );
}
