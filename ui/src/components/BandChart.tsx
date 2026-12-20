import type { KPoint } from "../generated/results";
import { percent } from "../lib/format";

export interface BandSeries {
  id: string;
  label: string;
  /** Categorical slot, fixed per entity so colour follows the series, never its rank. */
  slot: number;
  points: readonly KPoint[];
}

const W = 640;
const H = 320;
const M = { top: 16, right: 120, bottom: 52, left: 60 };
const Y_TICKS = [0, 0.25, 0.5, 0.75, 1];
const SHAPES = ["circle", "square", "triangle", "diamond"] as const;

interface Scale {
  x: (k: number) => number;
  y: (v: number) => number;
  ks: number[];
}

function makeScale(series: readonly BandSeries[]): Scale {
  const maxK = Math.max(2, ...series.flatMap((s) => s.points.map((p) => p.k)));
  const ks = Array.from({ length: maxK }, (_, i) => i + 1);
  return {
    x: (k) => M.left + ((k - 1) / (maxK - 1)) * (W - M.left - M.right),
    y: (v) => M.top + (1 - Math.min(Math.max(v, 0), 1)) * (H - M.top - M.bottom),
    ks,
  };
}

function Axes({ scale }: { scale: Scale }) {
  const bottom = H - M.bottom;
  return (
    <g className="axis">
      {Y_TICKS.map((t) => (
        <g key={t}>
          <line className="grid" x1={M.left} x2={W - M.right} y1={scale.y(t)} y2={scale.y(t)} />
          <text x={M.left - 8} y={scale.y(t)} dy="0.32em" textAnchor="end">{percent(t)}</text>
        </g>
      ))}
      {scale.ks.map((k) => (
        <text key={k} x={scale.x(k)} y={bottom + 18} textAnchor="middle">{k}</text>
      ))}
      <line className="axis__line" x1={M.left} x2={W - M.right} y1={bottom} y2={bottom} />
      <text className="axis__title" x={(M.left + W - M.right) / 2} y={H - 8} textAnchor="middle">
        k: number of trials of a task that must all pass
      </text>
      <text className="axis__title" transform={`translate(14 ${String((M.top + bottom) / 2)}) rotate(-90)`} textAnchor="middle">
        pass^k (%)
      </text>
    </g>
  );
}

function bandPath(points: readonly KPoint[], scale: Scale): string {
  const upper = points.map((p) => `${scale.x(p.k).toFixed(1)},${scale.y(p.interval.hi).toFixed(1)}`);
  const lower = [...points].reverse().map((p) => `${scale.x(p.k).toFixed(1)},${scale.y(p.interval.lo).toFixed(1)}`);
  return `M${[...upper, ...lower].join("L")}Z`;
}

function linePath(points: readonly KPoint[], scale: Scale): string {
  return `M${points.map((p) => `${scale.x(p.k).toFixed(1)},${scale.y(p.interval.estimate).toFixed(1)}`).join("L")}`;
}

export function Marker({ shape, x, y }: { shape: (typeof SHAPES)[number]; x: number; y: number }) {
  if (shape === "circle") return <circle cx={x} cy={y} r={4.5} />;
  if (shape === "square") return <rect x={x - 4} y={y - 4} width={8} height={8} />;
  if (shape === "triangle") return <path d={`M${String(x)},${String(y - 5.5)}L${String(x + 5.5)},${String(y + 4)}L${String(x - 5.5)},${String(y + 4)}Z`} />;
  return <path d={`M${String(x)},${String(y - 5.5)}L${String(x + 5.5)},${String(y)}L${String(x)},${String(y + 5.5)}L${String(x - 5.5)},${String(y)}Z`} />;
}

export function shapeOf(slot: number): (typeof SHAPES)[number] {
  return SHAPES[slot % SHAPES.length] ?? "circle";
}

function pointTitle(series: BandSeries, p: KPoint): string {
  const excluded = (p.excluded_tasks ?? []).length;
  const note = excluded > 0 ? `, ${String(excluded)} excluded with fewer than k trials` : "";
  return `${series.label}, k = ${String(p.k)}: pass^k ${percent(p.interval.estimate, 1)}, 95% interval ${percent(p.interval.lo, 1)} to ${percent(p.interval.hi, 1)}, ${String(p.n_tasks)} tasks${note}`;
}

function SeriesMarks({ series, scale }: { series: BandSeries; scale: Scale }) {
  const shape = shapeOf(series.slot);
  return (
    <g className={`series series--${String(series.slot)}`}>
      {series.points.length > 0 && (
        <>
          <path className="series__band" d={bandPath(series.points, scale)} />
          <path className="series__line" d={linePath(series.points, scale)} />
        </>
      )}
      {series.points.map((p) => (
        <g key={p.k} className="series__marker">
          <title>{pointTitle(series, p)}</title>
          <Marker shape={shape} x={scale.x(p.k)} y={scale.y(p.interval.estimate)} />
        </g>
      ))}
    </g>
  );
}

/** Spreads end labels apart so they never overlap; keeps their order. */
export function spreadLabels(ys: readonly number[], gap: number): number[] {
  const order = ys.map((y, i) => ({ y, i })).sort((a, b) => a.y - b.y);
  const placed: number[] = new Array<number>(ys.length).fill(0);
  let last = -Infinity;
  for (const { y, i } of order) {
    last = Math.max(y, last + gap);
    placed[i] = last;
  }
  return placed;
}

function EndLabels({ series, scale }: { series: readonly BandSeries[]; scale: Scale }) {
  const ends = series.map((s) => s.points[s.points.length - 1]);
  const ys = spreadLabels(ends.map((p) => scale.y(p?.interval.estimate ?? 0)), 16);
  return (
    <g className="end-labels">
      {series.map((s, i) => {
        const end = ends[i];
        if (end === undefined) return null;
        return (
          <text key={s.id} x={scale.x(end.k) + 10} y={ys[i]} dy="0.32em">
            {s.label} {percent(end.interval.estimate)}
          </text>
        );
      })}
    </g>
  );
}

interface BandChartProps {
  title: string;
  description: string;
  series: readonly BandSeries[];
}

/** Lines with interval bands, one per series. Shape and end label repeat what colour encodes. */
export function BandChart({ title, description, series }: BandChartProps) {
  const scale = makeScale(series);
  return (
    <svg className="chart band-chart" viewBox={`0 0 ${String(W)} ${String(H)}`} role="img" aria-labelledby="band-title band-desc">
      <title id="band-title">{title}</title>
      <desc id="band-desc">{description}</desc>
      <Axes scale={scale} />
      {series.map((s) => <SeriesMarks key={s.id} series={s} scale={scale} />)}
      <EndLabels series={series} scale={scale} />
    </svg>
  );
}

export function Legend({ series }: { series: readonly BandSeries[] }) {
  return (
    <ul className="legend" aria-label="Legend">
      {series.map((s) => (
        <li key={s.id} className={`legend__item series--${String(s.slot)}`}>
          <svg className="legend__swatch" viewBox="0 0 28 12" aria-hidden="true">
            <line className="series__line" x1={0} x2={28} y1={6} y2={6} />
            <g className="series__marker"><Marker shape={shapeOf(s.slot)} x={14} y={6} /></g>
          </svg>
          {s.label}
        </li>
      ))}
      <li className="legend__item">
        <svg className="legend__swatch" viewBox="0 0 28 12" aria-hidden="true">
          <rect className="legend__band" x={0} y={1} width={28} height={10} />
        </svg>
        95% interval (task-level bootstrap)
      </li>
    </ul>
  );
}
