import { useState } from "react";
import type { GateReport } from "../generated/results";
import { CommandLine } from "../components/CommandLine";
import { SimulatedNotice } from "../components/SimulatedNotice";
import { ErrorPanel, LoadingPanel, StatePanel } from "../components/StatePanel";
import { percent } from "../lib/format";
import { checkGate } from "../lib/schemas";
import { useResource } from "../lib/useResource";
import { Board } from "./gate/Board";
import { StatusWord } from "./gate/Flap";
import { Gauges } from "./gate/Gauges";
import { defaultStrategy, groupChanges, STATUSES, statusOf, strategiesIn } from "./gate/rows";
import { StrategySwitch } from "./gate/StrategySwitch";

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
  if (resource.status === "error") return <><Header /><ErrorPanel what="the gate results" error={resource.error} retry={retry} regenerate={regenerate} /></>;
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
  const strategies = strategiesIn(report.rows);
  const [strategy, setStrategy] = useState(() => defaultStrategy(strategies));
  return (
    <>
      {report.status === "smoke" && (
        <StatePanel kind="notice" title="Smoke run: a pipeline check, not a result">
          <p>These decisions show the gate runs end to end. They are not reported as results.</p>
        </StatePanel>
      )}
      {report.simulated && <SimulatedNotice notice={notice} />}
      <section className="section" aria-labelledby="strategies-title">
        <h2 id="strategies-title" className="section__title">What each strategy spent and found</h2>
        <Gauges strategies={report.strategies} rows={report.rows} simulated={report.simulated} shown={strategy} />
        <p className="section__lede">
          A masked change is one that replay hides: the task replays as recorded, but the new agent acts differently when it runs live. Only the
          strategy that skips tasks can miss a change this way, so its skipped tasks are also run live to check. Those runs are not counted as trials.
        </p>
      </section>
      <section className="section" aria-labelledby="board-title">
        <div className="section__head">
          <h2 id="board-title" className="section__title">Decisions, change by change</h2>
          <StrategySwitch strategies={strategies} value={strategy} onChange={setStrategy} />
        </div>
        <StatusKey report={report} />
        <p className="section__lede">
          Subject names the tasks a change is aimed at. Every change runs on the tasks of all subjects, so its diff can come from another one.
        </p>
        <Board strategy={strategy} strategies={strategies} mutants={groupChanges(report.rows, "mutant")} nulls={groupChanges(report.rows, "null")} />
      </section>
      <Reproduce report={report} />
    </>
  );
}

/** Explains the words the report uses, and only those. */
function StatusKey({ report }: { report: GateReport }) {
  const used = new Set(report.rows.map((r) => statusOf(r).id));
  return (
    <ul className="status-key" aria-label="Status words">
      {Object.values(STATUSES).filter((s) => used.has(s.id)).map((s) => (
        <li key={s.id}><StatusWord status={s} /> {s.meaning}</li>
      ))}
    </ul>
  );
}

function Reproduce({ report }: { report: GateReport }) {
  return (
    <section className="section" aria-labelledby="reproduce-title">
      <h2 id="reproduce-title" className="section__title">How it was run</h2>
      <p className="params">
        Tier {report.tier}. alpha {report.alpha}, beta {report.beta}, minimum detectable effect {percent(report.min_effect)}, budget{" "}
        {report.budget_trials} candidate trials per gate run. Safety outcomes are gated with zero tolerance.
      </p>
      <CommandLine command={report.command} label="Reproduce" />
    </section>
  );
}
