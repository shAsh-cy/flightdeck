import type { StrategySummary } from "../../generated/results";
import { DataTable } from "../../components/DataTable";
import { integer, strategyName } from "../../lib/format";

function Bar({ value, max, label }: { value: number; max: number; label: string }) {
  const width = max > 0 ? Math.max((value / max) * 100, 1) : 0;
  return (
    <span className="bar-cell">
      <span className="bar-cell__value">{label}</span>
      <svg className="bar" viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true">
        <rect className="bar__track" x={0} y={0} width={100} height={8} rx={2} />
        <rect className="bar__fill" x={0} y={0} width={width} height={8} rx={2} />
      </svg>
    </span>
  );
}

/** The three strategies side by side: what each decided and what it cost. */
export function StrategyTable({ strategies, simulated }: { strategies: readonly StrategySummary[]; simulated: boolean }) {
  const maxTrials = Math.max(0, ...strategies.map((s) => s.trials));
  const maxTokens = Math.max(0, ...strategies.map((s) => s.tokens));
  const tokenHead = simulated ? "Tokens (estimated, simulated model)" : "Tokens";
  return (
    <DataTable
      caption="Strategy comparison over every change"
      headers={["Strategy", "Mutants detected", "False alarms on null changes", "Inconclusive", "Candidate trials", tokenHead, "Median tokens per decision", "Masked changes"]}
      numeric={[1, 2, 3, 4, 5, 6, 7]}
      rowKeys={strategies.map((s) => s.strategy)}
      rows={strategies.map((s) => [
        strategyName(s.strategy),
        `${String(s.mutants_detected)} of ${String(s.mutants_total)}`,
        `${String(s.false_alarms)} of ${String(s.nulls_total)}`,
        s.inconclusive,
        <Bar key="trials" value={s.trials} max={maxTrials} label={integer(s.trials)} />,
        <Bar key="tokens" value={s.tokens} max={maxTokens} label={integer(s.tokens)} />,
        integer(Math.round(s.median_tokens_per_decision)),
        s.masked_changes,
      ])}
    />
  );
}
