import type { NotRun, ReliabilitySeries } from "../../generated/results";
import { Badge } from "../../components/Badge";
import { StatePanel } from "../../components/StatePanel";
import { faultRateLabel } from "../../lib/format";

function rates(series: readonly ReliabilitySeries[]): string {
  return series.map((s) => faultRateLabel(s.fault_rate).toLowerCase()).join(", ");
}

/** Series that are not results: smoke runs are pipeline checks, not-run series give the command. */
export function SeriesStatus({ model, notRun, smoke }: { model: string; notRun: readonly ReliabilitySeries[]; smoke: readonly ReliabilitySeries[] }) {
  const notRunCommands = [...new Set(notRun.map((s) => s.command))];
  return (
    <>
      {notRunCommands.map((command) => (
        <StatePanel key={command} kind="not-run" title={`Experiment not run for ${model}`} command={command} commandLabel="Run it">
          <p>Fault rates waiting for a run: {rates(notRun.filter((s) => s.command === command))}.</p>
        </StatePanel>
      ))}
      {smoke.map((s) => (
        <StatePanel key={`${s.command}-${String(s.fault_rate)}`} kind="notice" title={`Smoke run on ${model}: a pipeline check, not a result`} command={s.command} commandLabel="Command">
          <p>
            <Badge tone="warn" icon="alert">Pipeline check</Badge> {s.n_tasks} tasks, {s.trials_per_task} trials each, {faultRateLabel(s.fault_rate).toLowerCase()}.
            It shows the pipeline runs end to end on this model. Its numbers are not reported.
          </p>
        </StatePanel>
      ))}
    </>
  );
}

/** A reason as a sentence: capitalised, with a full stop. */
export function sentence(text: string): string {
  const trimmed = text.trim().replace(/\.$/, "");
  return trimmed === "" ? "" : `${trimmed.charAt(0).toUpperCase()}${trimmed.slice(1)}.`;
}

export function NotRunList({ items }: { items: readonly NotRun[] }) {
  if (items.length === 0) return null;
  return (
    <section className="section" aria-labelledby="not-run-title">
      <h2 id="not-run-title" className="section__title">Experiments not run</h2>
      <div className="grid-2">
        {items.map((item) => (
          <StatePanel key={item.experiment} kind="not-run" title={`${item.experiment}: not run`} command={item.command} commandLabel="Run it">
            <p>
              {sentence(item.reason)} Estimated duration: {item.estimated_duration}.
            </p>
          </StatePanel>
        ))}
      </div>
    </section>
  );
}
