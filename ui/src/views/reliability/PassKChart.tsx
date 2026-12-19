import type { ReliabilityReport } from "../../generated/results";
import { BandChart, Legend, type BandSeries } from "../../components/BandChart";
import { DataTable } from "../../components/DataTable";
import { percent } from "../../lib/format";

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

interface PassKChartProps {
  model: string;
  series: readonly BandSeries[];
  report: ReliabilityReport;
}

export function PassKChart({ model, series, report }: PassKChartProps) {
  const first = report.series.find((s) => s.model === model && s.status === "measured");
  const n = first === undefined ? "" : `${String(first.n_tasks)} tasks, ${String(first.trials_per_task)} trials per task. `;
  return (
    <figure className="figure">
      <figcaption className="figure__caption">
        <span className="figure__title">pass^k by fault rate, {model}</span>
        <span className="muted">
          {n}pass^k is the chance that k independent trials of a task all pass, averaged over tasks.
        </span>
      </figcaption>
      <Legend series={series} />
      <div className="scroll-x" role="region" aria-label="pass^k chart" tabIndex={0}>
        <BandChart
          title={`pass^k for k = 1 to 8, ${model}`}
          description={series.map((s) => `${s.label}: from ${percent(s.points[0]?.interval.estimate ?? 0)} at k = 1 to ${percent(s.points[s.points.length - 1]?.interval.estimate ?? 0)} at k = ${String(s.points.length)}.`).join(" ")}
          series={series}
        />
      </div>
      <details className="details">
        <summary>Data table</summary>
        <DataTable
          caption={`pass^k values, ${model}`}
          headers={["Fault rate", "k", "pass^k", "95% interval", "Tasks", "Excluded tasks"]}
          numeric={[1, 2, 4]}
          rows={dataRows(series)}
        />
      </details>
    </figure>
  );
}
