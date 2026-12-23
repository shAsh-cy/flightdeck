import type { ReliabilityReport, ReliabilitySeries, RunStatus } from "../../generated/results";
import type { BandSeries } from "../../components/BandChart";
import { faultRateLabel } from "../../lib/format";

export interface ModelOption {
  model: string;
  status: RunStatus;
  simulated: boolean;
}

const RANK: Record<RunStatus, number> = { measured: 0, smoke: 1, not_run: 2 };

/** One option per model, with its best status: measured over smoke over not run. */
export function modelOptions(report: ReliabilityReport): ModelOption[] {
  const byModel = new Map<string, ModelOption>();
  for (const s of report.series) {
    const seen = byModel.get(s.model);
    if (seen === undefined || RANK[s.status] < RANK[seen.status]) {
      byModel.set(s.model, { model: s.model, status: s.status, simulated: s.simulated });
    }
  }
  return [...byModel.values()];
}

export function defaultModel(options: readonly ModelOption[]): string | null {
  return (options.find((o) => o.status === "measured") ?? options[0])?.model ?? null;
}

const STATUS_TEXT: Record<RunStatus, string> = { measured: "measured", smoke: "pipeline check", not_run: "not run" };

/** A simulated run is never called measured: nothing about an LLM was measured. */
export function optionText({ model, status, simulated }: ModelOption): string {
  if (!simulated) return `${model} (${STATUS_TEXT[status]})`;
  return status === "measured" ? `${model} (simulated)` : `${model} (simulated, ${STATUS_TEXT[status]})`;
}

function plural(count: number, noun: string): string {
  return `${String(count)} ${noun}${count === 1 ? "" : "s"}`;
}

/** The model and the n behind its curves; empty when it has no results. */
export function sampleText(report: ReliabilityReport, model: string): string {
  const runs = seriesOf(report, model, "measured");
  const first = runs[0];
  if (first === undefined) return "";
  const n = runs.reduce((sum, s) => sum + s.n_tasks * s.trials_per_task, 0);
  return `${model}: ${plural(first.n_tasks, "task")}, ${plural(first.trials_per_task, "trial")} per task at each fault rate, n = ${String(n)} trials`;
}

/** Colour slot per fault rate across the whole report, so a rate keeps its colour on every model. */
export function bandSeries(report: ReliabilityReport, model: string, metric: "pass_hat_k" | "pass_at_k"): BandSeries[] {
  const rates = [...new Set(report.series.map((s) => s.fault_rate))].sort((a, b) => a - b);
  return seriesOf(report, model, "measured")
    .filter((s) => s[metric].length > 0)
    .sort((a, b) => a.fault_rate - b.fault_rate)
    .map((s) => ({
      id: `${s.model}-${String(s.fault_rate)}`,
      label: faultRateLabel(s.fault_rate),
      slot: rates.indexOf(s.fault_rate),
      points: [...s[metric]].sort((a, b) => a.k - b.k),
    }));
}

export function seriesOf(report: ReliabilityReport, model: string, status: RunStatus): ReliabilitySeries[] {
  return report.series.filter((s) => s.model === model && s.status === status);
}
