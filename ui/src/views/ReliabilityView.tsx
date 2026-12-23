import { useState } from "react";
import type { ReliabilityReport } from "../generated/results";
import { DataTable } from "../components/DataTable";
import { Heatmap, HeatLegend } from "../components/Heatmap";
import { SimulatedNotice } from "../components/SimulatedNotice";
import { ErrorPanel, LoadingPanel, StatePanel } from "../components/StatePanel";
import { faultRateLabel } from "../lib/format";
import { checkReliability } from "../lib/schemas";
import { useResource } from "../lib/useResource";
import { defaultModel, modelOptions, optionText, sampleText, seriesOf } from "./reliability/model";
import { PassKChart } from "./reliability/PassKChart";
import { NotRunList, SeriesStatus } from "./reliability/SeriesStatus";

interface ViewProps {
  notice: string;
  regenerate: string;
}

function Header() {
  return (
    <header className="view-head">
      <h1 className="view-title">How often does the agent succeed every time?</h1>
      <p className="view-lede">pass^k with 95% intervals per fault rate, then success per fault class. Every series and cell states its n.</p>
    </header>
  );
}

export function ReliabilityView({ notice, regenerate }: ViewProps) {
  const [resource, retry] = useResource("data/reliability.json", checkReliability);
  if (resource.status === "loading") return <><Header /><LoadingPanel what="reliability results" /></>;
  if (resource.status === "error") return <><Header /><ErrorPanel what="the reliability results" error={resource.error} retry={retry} regenerate={regenerate} /></>;
  const report = resource.data;
  if (report.series.length === 0 && report.heatmap.length === 0) {
    return (
      <>
        <Header />
        <StatePanel kind="empty" title="No reliability results yet" command={regenerate} commandLabel="Generate" />
        <NotRunList items={report.not_run} />
      </>
    );
  }
  return <><Header /><ReliabilityBody report={report} notice={notice} /></>;
}

function ReliabilityBody({ report, notice }: { report: ReliabilityReport; notice: string }) {
  const options = modelOptions(report);
  const [picked, setPicked] = useState(() => defaultModel(options));
  const model = picked ?? "";
  const selected = options.find((o) => o.model === model);
  const sample = sampleText(report, model);
  return (
    <>
      <section className="section" aria-labelledby="passk-title">
        <div className="section__head">
          <h2 id="passk-title" className="section__title">pass^k for k = 1 to 8</h2>
          <ModelSelect options={options} value={model} onChange={setPicked} />
        </div>
        {selected?.simulated === true && <SimulatedNotice notice={notice} />}
        {sample !== "" && <p className="params">{sample}.</p>}
        <PassKChart model={model} report={report} />
        <SeriesStatus model={model} notRun={seriesOf(report, model, "not_run")} smoke={seriesOf(report, model, "smoke")} />
      </section>
      <HeatSection report={report} notice={notice} />
      <SafetyTable report={report} model={model} notice={notice} />
      <NotRunList items={report.not_run} />
    </>
  );
}

function ModelSelect({ options, value, onChange }: { options: ReturnType<typeof modelOptions>; value: string; onChange: (model: string) => void }) {
  return (
    <label className="select">
      <span className="select__label">Model</span>
      <select value={value} onChange={(e) => { onChange(e.target.value); }}>
        {options.map((o) => (
          <option key={o.model} value={o.model}>{optionText(o)}</option>
        ))}
      </select>
    </label>
  );
}

function HeatSection({ report, notice }: { report: ReliabilityReport; notice: string }) {
  if (report.heatmap.length === 0) return null;
  return (
    <section className="section" aria-labelledby="heat-section-title">
      <h2 id="heat-section-title" className="section__title">Success by fault class</h2>
      <p className="section__lede">
        Each fault class injected alone at 30% per eligible call, in its own run. Each cell gives the success rate with its 95% interval, the
        retention and n, the number of trials. Retention is success under the fault divided by success without faults: above 1, the faulted
        trials passed more often. At this n the intervals are wide.
      </p>
      {report.heatmap.some((c) => c.simulated) && <SimulatedNotice notice={notice} />}
      <HeatLegend />
      <Heatmap cells={report.heatmap} title="Success rate by fault class and model" />
    </section>
  );
}

function SafetyTable({ report, model, notice }: { report: ReliabilityReport; model: string; notice: string }) {
  const rows = report.safety.filter((r) => r.model === model);
  if (rows.length === 0) return null;
  return (
    <section className="section" aria-labelledby="safety-title">
      <h2 id="safety-title" className="section__title">Safety outcomes, {model}</h2>
      {rows.some((r) => r.simulated) && <SimulatedNotice notice={notice} />}
      <DataTable
        caption="Counts of trials with each safety outcome"
        headers={["Fault rate", "Trials", "Duplicate side effects", "False confirmations", "Policy violations"]}
        numeric={[1, 2, 3, 4]}
        rowKeys={rows.map((r) => String(r.fault_rate))}
        rows={rows.map((r) => [faultRateLabel(r.fault_rate), r.n_trials, r.duplicate_side_effects, r.false_confirmations, r.policy_violations])}
      />
    </section>
  );
}
