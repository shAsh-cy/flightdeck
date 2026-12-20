import type { AlignedRow, Scenario, TrajectoryView } from "../../generated/results";
import { rowsOf, type VisualRow } from "../../lib/alignment";
import { Icon } from "../../components/Icon";
import { EmptySlot, StepCard } from "../../components/StepCard";

export interface LaneContext {
  scenario: Scenario;
  selected: number | null;
  onSelect: (row: number) => void;
  expandedRuns: ReadonlySet<number>;
  onToggleRun: (first: number) => void;
}

function stepAt(trajectory: TrajectoryView, index: number | null) {
  return index === null ? undefined : trajectory.steps.find((s) => s.index === index);
}

interface CellProps {
  ctx: LaneContext;
  row: number | null;
  side: "base" | "cand";
  /** Every alignment row on this line: selecting one expands both cards. */
  rows: readonly number[];
}

/** Whether the two sides of an alignment row were sent at different virtual times. */
function timesDiffer(ctx: LaneContext, aligned: AlignedRow | undefined): boolean {
  if (aligned === undefined) return false;
  const base = stepAt(ctx.scenario.baseline, aligned.base);
  const cand = stepAt(ctx.scenario.candidate, aligned.cand);
  return base !== undefined && cand !== undefined && (base.vt_ms ?? 0) !== (cand.vt_ms ?? 0);
}

function Cell({ ctx, row, side, rows }: CellProps) {
  const lane = side === "base" ? "Baseline" : "Candidate";
  const aligned = row === null ? undefined : ctx.scenario.alignment[row];
  const trajectory = side === "base" ? ctx.scenario.baseline : ctx.scenario.candidate;
  const position = aligned?.[side] ?? null;
  const step = stepAt(trajectory, position);
  if (row === null || position === null || step === undefined) return <EmptySlot lane={lane} />;
  // Numbered within its own trajectory, from 1, as the walkthrough names it.
  return <StepCard step={step} number={position + 1} showTime={timesDiffer(ctx, aligned)} lane={lane} expanded={ctx.selected !== null && rows.includes(ctx.selected)} onSelect={() => { ctx.onSelect(row); }} />;
}

function Gutter({ same }: { same: boolean }) {
  return (
    <span className={`gutter${same ? "" : " gutter--diff"}`}>
      <Icon name={same ? "equal" : "not-equal"} label={same ? "Steps match" : "Steps differ"} />
    </span>
  );
}

function rowClass(ctx: LaneContext, rows: readonly number[], kind: string): string {
  const parts = ["row", `row--${kind}`];
  if (ctx.selected !== null && rows.includes(ctx.selected)) parts.push("row--selected");
  if (ctx.scenario.first_divergence !== null && rows.includes(ctx.scenario.first_divergence)) parts.push("row--divergence");
  return parts.join(" ");
}

function PairRow({ ctx, rows, base, cand, same }: { ctx: LaneContext; rows: number[]; base: number | null; cand: number | null; same: boolean }) {
  const divergence = ctx.scenario.first_divergence;
  return (
    <li className={rowClass(ctx, rows, same ? "match" : "change")} data-rows={rows.join(" ")}>
      {divergence !== null && rows.includes(divergence) && (
        <p className="row__flag">
          <Icon name="alert" /> First divergence
        </p>
      )}
      <Gutter same={same} />
      <Cell ctx={ctx} row={base} side="base" rows={rows} />
      <Cell ctx={ctx} row={cand} side="cand" rows={rows} />
    </li>
  );
}

function RunRow({ ctx, rows }: { ctx: LaneContext; rows: number[] }) {
  const first = rows[0] ?? 0;
  const expanded = ctx.expandedRuns.has(first) || (ctx.selected !== null && rows.includes(ctx.selected));
  const toggle = (
    <li className="row row--run" data-rows={rows.join(" ")}>
      <button type="button" className="run" aria-expanded={expanded} onClick={() => { ctx.onToggleRun(first); }}>
        <Icon name={expanded ? "chevron-down" : "chevron-right"} />
        <Icon name="equal" />
        <span>
          {rows.length} steps match
          <span className="run__hint">{expanded ? "Hide" : "Show"} steps</span>
        </span>
      </button>
    </li>
  );
  if (!expanded) return toggle;
  return (
    <>
      {toggle}
      {rows.map((row) => <PairRow key={row} ctx={ctx} rows={[row]} base={row} cand={row} same />)}
    </>
  );
}

export function VisualRowView({ ctx, visual }: { ctx: LaneContext; visual: VisualRow }) {
  if (visual.kind === "run") return <RunRow ctx={ctx} rows={visual.rows} />;
  if (visual.kind === "match") return <PairRow ctx={ctx} rows={rowsOf(visual)} base={visual.row} cand={visual.row} same />;
  return <PairRow ctx={ctx} rows={visual.rows} base={visual.base} cand={visual.cand} same={false} />;
}
