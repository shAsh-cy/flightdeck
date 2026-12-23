import { Fragment } from "react";
import type { FaultCell } from "../lib/schemas";
import { percent } from "../lib/format";

/** Bin edges for the sequential scale. Every bin is also printed in its cells as text. */
export const BINS = [0.5, 0.6, 0.7, 0.8, 0.9] as const;

export function binOf(value: number): number {
  return BINS.filter((edge) => value >= edge).length;
}

export function binLabel(bin: number): string {
  const lo = bin === 0 ? 0 : (BINS[bin - 1] ?? 0);
  const hi = BINS[bin] ?? 1;
  return bin === 0 ? `below ${percent(hi)}` : `${percent(lo)} to ${percent(hi)}`;
}

function unique(values: readonly string[]): string[] {
  return [...new Set(values)];
}

/** "tool:latency" is the operator latency on the tool channel. */
export function splitClass(faultClass: string): { channel: string; operator: string } {
  const match = /^(\w+)[: ](.+)$/.exec(faultClass);
  return { channel: match?.[1] ?? "other", operator: match?.[2] ?? faultClass };
}

/** Long operator names may break after an underscore, and only there. */
function OperatorName({ name }: { name: string }) {
  const parts = name.split("_");
  return parts.map((part, i) => (
    <Fragment key={`${part}-${String(i)}`}>{part}{i < parts.length - 1 && <>_<wbr /></>}</Fragment>
  ));
}

/** A cell whose fault never fired says nothing about the fault, whatever its success rate. */
function neverFired(cell: FaultCell): boolean {
  return cell.fired_trials === 0;
}

function IntervalBar({ lo, hi, estimate }: { lo: number; hi: number; estimate: number }) {
  return (
    <svg className="heat__interval" viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true">
      <line x1={0} x2={100} y1={4} y2={4} opacity={0.35} />
      <rect x={lo * 100} y={2.5} width={(hi - lo) * 100} height={3} />
      <rect x={Math.min(estimate * 100, 99) - 0.5} y={0} width={1.5} height={8} />
    </svg>
  );
}

function Exercised({ cell }: { cell: FaultCell }) {
  const { success, retention } = cell;
  return (
    <>
      <p className="heat__value">{percent(success.estimate)}</p>
      <IntervalBar {...success} />
      <p className="heat__line">95% interval {percent(success.lo)} to {percent(success.hi)}</p>
      <p className="heat__line">{retention === null ? "retention undefined" : `retention ${retention.estimate.toFixed(2)}`}</p>
      <p className="heat__line">
        n={cell.n_trials}{cell.fired_trials !== undefined && `, fault fired in ${String(cell.fired_trials)}`}
      </p>
    </>
  );
}

function Cell({ cell }: { cell: FaultCell }) {
  const idle = neverFired(cell);
  return (
    <li className={`heat heat--${idle ? "idle" : String(binOf(cell.success.estimate))}`}>
      <p className="heat__name mono"><OperatorName name={splitClass(cell.fault_class).operator} /></p>
      {idle ? (
        <>
          <p className="heat__value heat__value--idle">not exercised</p>
          <p className="heat__line">The fault fired in none of its trials, n={cell.n_trials}</p>
        </>
      ) : <Exercised cell={cell} />}
    </li>
  );
}

function ModelMatrix({ model, cells }: { model: string; cells: readonly FaultCell[] }) {
  const channels = unique(cells.map((c) => splitClass(c.fault_class).channel));
  const simulated = cells.some((c) => c.simulated);
  return (
    <section className="matrix__model">
      <h3 className="matrix__title">{model}{simulated && <span className="muted"> (simulated)</span>}</h3>
      {channels.map((channel) => (
        <div key={channel} className="matrix__channel">
          <h4 className="plate">Faults on the {channel} channel</h4>
          <ul className="matrix__grid">
            {cells.filter((c) => splitClass(c.fault_class).channel === channel).map((c) => <Cell key={c.fault_class} cell={c} />)}
          </ul>
        </div>
      ))}
    </section>
  );
}

/** One lit panel per fault class, grouped by model and channel. Colour repeats the printed success rate. */
export function Heatmap({ cells, title }: { cells: readonly FaultCell[]; title: string }) {
  return (
    <div className="matrix" role="group" aria-label={title}>
      {unique(cells.map((c) => c.model)).map((model) => (
        <ModelMatrix key={model} model={model} cells={cells.filter((c) => c.model === model)} />
      ))}
    </div>
  );
}

export function HeatLegend() {
  return (
    <ul className="chart-legend heat-legend" aria-label="Colour scale: success rate under the fault">
      {[0, 1, 2, 3, 4, 5].map((bin) => (
        <li key={bin} className="chart-legend__item">
          <span className={`heat-legend__swatch heat--${String(bin)}`} aria-hidden="true" />
          {binLabel(bin)}
        </li>
      ))}
    </ul>
  );
}
