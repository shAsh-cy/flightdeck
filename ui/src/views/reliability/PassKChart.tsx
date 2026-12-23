import type { ReliabilityReport } from "../../generated/results";
import { BandChart, Legend, type BandSeries } from "../../components/BandChart";
import { DataTable } from "../../components/DataTable";
import { percent } from "../../lib/format";
import { bandSeries } from "./model";

function dataRows(series: readonly BandSeries[]) {
  return series.flatMap((s) =>
    s.points.map((p) => [
      s.label,
      p.k,
      percent(p.interval.estimate, 1),
      `${percent(p.interval.lo, 1)} to ${percent(p.interval.hi, 1)}`,
      p.n_tasks,
      (p.excluded_tasks ?? []).join(", ") || "none",
    ]),
  );
}

function describe(series: readonly BandSeries[]): string {
  return series
    .map((s) => {
      const [first, last] = [s.points[0], s.points[s.points.length - 1]];
      return `${s.label}: from ${percent(first?.interval.estimate ?? 0)} at k = 1 to ${percent(last?.interval.estimate ?? 0)} at k = ${String(last?.k ?? 0)}.`;
    })
    .join(" ");
}

interface PassKChartProps {
  model: string;
  report: ReliabilityReport;
}

/** pass^k as the main instrument, with pass@k from the same trials beside it. */
export function PassKChart({ model, report }: PassKChartProps) {
  const every = bandSeries(report, model, "pass_hat_k");
  const any = bandSeries(report, model, "pass_at_k");
  if (every.length === 0) return null;
  return (
    <div className="envelope">
      <figure className="instrument figure">
        <figcaption className="figure__caption">
          <span className="figure__title">pass^k: all k trials pass</span>
          <span className="muted">The chance that k independent trials of a task all pass, averaged over tasks.</span>
        </figcaption>
        <Legend series={every} />
        <BandChart title={`pass^k for k = 1 to 8, ${model}`} description={describe(every)} series={every} />
      </figure>
      {any.length > 0 && (
        <figure className="instrument figure">
          <figcaption className="figure__caption">
            <span className="figure__title">pass@k: at least one of k trials passes</span>
            <span className="muted">The same trials, counted the forgiving way: one success in k is enough.</span>
          </figcaption>
          <BandChart title={`pass@k for k = 1 to 8, ${model}`} description={describe(any)} series={any} metric="pass@k" axis="k: trials, at least one must pass" />
        </figure>
      )}
      <details className="details envelope__data">
        <summary>Data table</summary>
        <DataTable
          caption={`pass^k values, ${model}`}
          headers={["Fault rate", "k", "pass^k", "95% interval", "Tasks", "Excluded tasks"]}
          numeric={[1, 2, 4]}
          rows={dataRows(every)}
        />
      </details>
    </div>
  );
}
