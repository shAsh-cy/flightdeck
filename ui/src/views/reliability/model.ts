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

export function optionText(option: ModelOption): string {
  const sim = option.simulated ? "simulated, " : "";
  return `${option.model} (${sim}${STATUS_TEXT[option.status]})`;
}

/** Colour slot per fault rate across the whole report, so a rate keeps its colour on every model. */
export function bandSeries(report: ReliabilityReport, model: string): BandSeries[] {
  const rates = [...new Set(report.series.map((s) => s.fault_rate))].sort((a, b) => a - b);
  return report.series
    .filter((s) => s.model === model && s.status === "measured" && s.pass_hat_k.length > 0)
    .sort((a, b) => a.fault_rate - b.fault_rate)
    .map((s) => ({
      id: `${s.model}-${String(s.fault_rate)}`,
      label: faultRateLabel(s.fault_rate),
      slot: rates.indexOf(s.fault_rate),
      points: [...s.pass_hat_k].sort((a, b) => a.k - b.k),
    }));
}

export function seriesOf(report: ReliabilityReport, model: string, status: RunStatus): ReliabilitySeries[] {
  return report.series.filter((s) => s.model === model && s.status === status);
}
