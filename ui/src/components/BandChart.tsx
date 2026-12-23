import { useEffect, useId, useRef, useState, type RefObject } from "react";
import type { KPoint } from "../generated/results";
import { percent } from "../lib/format";
import { chartLayout, spreadLabels, textWidth, type Layout } from "./bandLayout";

export { spreadLabels };

export interface BandSeries {
  id: string;
  label: string;
  /** Categorical slot, fixed per entity so colour follows the series, never its rank. */
  slot: number;
  points: readonly KPoint[];
}

const Y_TICKS = [0, 0.25, 0.5, 0.75, 1];
const SHAPES = ["circle", "square", "triangle", "diamond"] as const;
const DEFAULT_WIDTH = 640;
const LINE_H = 14;

/**
 * The width of the chart's box. The chart is drawn in CSS pixels at that width rather than
 * scaled, so its text keeps its size on every screen and its margins can fit its labels.
 */
function useWidth(): [RefObject<HTMLDivElement | null>, number] {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(DEFAULT_WIDTH);
  useEffect(() => {
    const box = ref.current;
    if (box === null || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver((entries) => {
      const measured = Math.floor(entries[0]?.contentRect.width ?? 0);
      if (measured > 0) setWidth(measured);
    });
    observer.observe(box);
    return () => {
      observer.disconnect();
    };
  }, []);
  return [ref, width];
}

function Axes({ layout, metric, axis }: { layout: Layout; metric: string; axis: string }) {
  const { left, right, bottom } = layout;
  // The title is centred under the plot when it fits there, otherwise under the whole chart.
  const fits = textWidth(axis) <= right - left;
  return (
    <g className="axis">
      {Y_TICKS.map((t) => (
        <g key={t}>
          <line className="grid" x1={left} x2={right} y1={layout.y(t)} y2={layout.y(t)} />
          <text x={left - 8} y={layout.y(t)} dy="0.32em" textAnchor="end">{percent(t)}</text>
        </g>
      ))}
      {layout.ks.map((k) => (
        <text key={k} x={layout.x(k)} y={bottom + 20} textAnchor="middle">{k}</text>
      ))}
      <line className="axis__line" x1={left} x2={right} y1={bottom} y2={bottom} />
      <text className="axis__title" x={fits ? (left + right) / 2 : layout.width / 2} y={bottom + 44} textAnchor="middle">{axis}</text>
      <text className="axis__title" x={0} y={12}>{metric} (%)</text>
    </g>
  );
}

function bandPath(points: readonly KPoint[], layout: Layout): string {
  const upper = points.map((p) => `${layout.x(p.k).toFixed(1)},${layout.y(p.interval.hi).toFixed(1)}`);
  const lower = [...points].reverse().map((p) => `${layout.x(p.k).toFixed(1)},${layout.y(p.interval.lo).toFixed(1)}`);
  return `M${[...upper, ...lower].join("L")}Z`;
}

function linePath(points: readonly KPoint[], layout: Layout): string {
  return `M${points.map((p) => `${layout.x(p.k).toFixed(1)},${layout.y(p.interval.estimate).toFixed(1)}`).join("L")}`;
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

function pointTitle(series: BandSeries, p: KPoint, metric: string): string {
  const excluded = (p.excluded_tasks ?? []).length;
  const note = excluded > 0 ? `, ${String(excluded)} excluded with fewer than k trials` : "";
  return `${series.label}, k = ${String(p.k)}: ${metric} ${percent(p.interval.estimate, 1)}, 95% interval ${percent(p.interval.lo, 1)} to ${percent(p.interval.hi, 1)}, ${String(p.n_tasks)} tasks${note}`;
}

function SeriesMarks({ series, layout, metric }: { series: BandSeries; layout: Layout; metric: string }) {
  const shape = shapeOf(series.slot);
  return (
    <g className={`series series--${String(series.slot)}`}>
      {series.points.length > 0 && (
        <>
          <path className="series__band" d={bandPath(series.points, layout)} />
          <path className="series__line" d={linePath(series.points, layout)} />
        </>
      )}
      {series.points.map((p) => (
        <g key={p.k} className="series__marker">
          <title>{pointTitle(series, p, metric)}</title>
          <Marker shape={shape} x={layout.x(p.k)} y={layout.y(p.interval.estimate)} />
        </g>
      ))}
    </g>
  );
}

/** The name and last value of each series, on two lines so a narrow chart keeps room for its plot. */
function EndLabels({ series, layout }: { series: readonly BandSeries[]; layout: Layout }) {
  const drawn = series.flatMap((s) => {
    const end = s.points[s.points.length - 1];
    return end === undefined ? [] : [{ id: s.id, label: s.label, k: end.k, value: end.interval.estimate }];
  });
  const ys = spreadLabels(drawn.map((d) => layout.y(d.value)), 2 * LINE_H + 4, { min: LINE_H, max: layout.bottom - LINE_H });
  return (
    <g className="end-labels">
      {drawn.map((d, i) => (
        <text key={d.id} x={layout.x(d.k) + 12} y={(ys[i] ?? 0) - 3}>
          <tspan>{d.label}</tspan>
          <tspan className="end-labels__value" x={layout.x(d.k) + 12} dy={LINE_H}>{percent(d.value)}</tspan>
        </text>
      ))}
    </g>
  );
}

interface BandChartProps {
  title: string;
  description: string;
  series: readonly BandSeries[];
  /** What the y axis shows. */
  metric?: string;
  /** What k means for this metric. */
  axis?: string;
}

/** Lines with interval bands, one per series. Shape and end label repeat what colour encodes. */
export function BandChart({ title, description, series, metric = "pass^k", axis = "k: trials of a task that must all pass" }: BandChartProps) {
  const [box, width] = useWidth();
  const id = useId();
  const maxK = Math.max(2, ...series.flatMap((s) => s.points.map((p) => p.k)));
  const layout = chartLayout(width, maxK, series.map((s) => s.label));
  return (
    <div className="chart-box" ref={box}>
      <svg className="chart band-chart" width={width} height={layout.height} role="img" aria-labelledby={`${id}-title ${id}-desc`}>
        <title id={`${id}-title`}>{title}</title>
        <desc id={`${id}-desc`}>{description}</desc>
        <Axes layout={layout} metric={metric} axis={axis} />
        {series.map((s) => <SeriesMarks key={s.id} series={s} layout={layout} metric={metric} />)}
        <EndLabels series={series} layout={layout} />
      </svg>
    </div>
  );
}

export function Legend({ series }: { series: readonly BandSeries[] }) {
  return (
    <ul className="chart-legend" aria-label="Legend">
      {series.map((s) => (
        <li key={s.id} className={`chart-legend__item series--${String(s.slot)}`}>
          <svg className="chart-legend__swatch" viewBox="0 0 28 12" aria-hidden="true">
            <line className="series__line" x1={0} x2={28} y1={6} y2={6} />
            <g className="series__marker"><Marker shape={shapeOf(s.slot)} x={14} y={6} /></g>
          </svg>
          {s.label}
        </li>
      ))}
      <li className="chart-legend__item">
        <svg className="chart-legend__swatch" viewBox="0 0 28 12" aria-hidden="true">
          <rect className="chart-legend__band" x={0} y={1} width={28} height={10} />
        </svg>
        95% interval (task-level bootstrap)
      </li>
    </ul>
  );
}
