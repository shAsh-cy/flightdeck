import type { HeatCell } from "../generated/results";
import { percent } from "../lib/format";

const LABEL_W = 210;
const COL_W = 150;
const ROW_H = 34;
const HEAD_H = 52;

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

function cellTitle(cell: HeatCell): string {
  const s = cell.success;
  return `${cell.fault_class}, ${cell.model}: success ${percent(s.estimate, 1)}, 95% interval ${percent(s.lo, 1)} to ${percent(s.hi, 1)}, n = ${String(cell.n_trials)} trials`;
}

function Cell({ cell, x, y }: { cell: HeatCell; x: number; y: number }) {
  return (
    <g className={`heat heat--${String(binOf(cell.success.estimate))}`}>
      <title>{cellTitle(cell)}</title>
      <rect x={x + 1} y={y + 1} width={COL_W - 2} height={ROW_H - 2} rx={3} />
      <text x={x + COL_W / 2} y={y + ROW_H / 2} dy="0.32em" textAnchor="middle">
        <tspan className="heat__value">{percent(cell.success.estimate)}</tspan>
        <tspan className="heat__n"> n={cell.n_trials}</tspan>
      </text>
    </g>
  );
}

function ColumnHeads({ models, simulated }: { models: readonly string[]; simulated: ReadonlySet<string> }) {
  return models.map((model, c) => (
    <text key={model} className="heat__head" x={LABEL_W + c * COL_W + COL_W / 2} y={20} textAnchor="middle">
      <tspan x={LABEL_W + c * COL_W + COL_W / 2}>{model}</tspan>
      {simulated.has(model) && <tspan x={LABEL_W + c * COL_W + COL_W / 2} dy="1.3em" className="heat__sub">simulated</tspan>}
    </text>
  ));
}

/** Fault class by model. Cells print their value and n; colour repeats the value. */
export function Heatmap({ cells, title }: { cells: readonly HeatCell[]; title: string }) {
  const classes = unique(cells.map((c) => c.fault_class));
  const models = unique(cells.map((c) => c.model));
  const simulated = new Set(cells.filter((c) => c.simulated).map((c) => c.model));
  const width = LABEL_W + models.length * COL_W;
  const height = HEAD_H + classes.length * ROW_H;
  return (
    <svg className="chart heatmap" viewBox={`0 0 ${String(width)} ${String(height)}`} width={width} role="img" aria-labelledby="heat-title">
      <title id="heat-title">{title}</title>
      <ColumnHeads models={models} simulated={simulated} />
      {classes.map((fc, r) => (
        <text key={fc} className="heat__row" x={LABEL_W - 10} y={HEAD_H + r * ROW_H + ROW_H / 2} dy="0.32em" textAnchor="end">
          {fc}
        </text>
      ))}
      {cells.map((cell) => (
        <Cell key={`${cell.fault_class}|${cell.model}`} cell={cell} x={LABEL_W + models.indexOf(cell.model) * COL_W} y={HEAD_H + classes.indexOf(cell.fault_class) * ROW_H} />
      ))}
    </svg>
  );
}

export function HeatLegend() {
  return (
    <ul className="legend heat-legend" aria-label="Colour scale: success rate under the fault">
      {[0, 1, 2, 3, 4, 5].map((bin) => (
        <li key={bin} className={`legend__item heat heat--${String(bin)}`}>
          <svg className="legend__swatch legend__swatch--block" viewBox="0 0 16 12" aria-hidden="true">
            <rect x={0} y={0} width={16} height={12} rx={2} />
          </svg>
          {binLabel(bin)}
        </li>
      ))}
    </ul>
  );
}
