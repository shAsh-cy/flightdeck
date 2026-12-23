import type { MutantRow, Strategy, StrategySummary } from "../../generated/results";
import { integer, strategyName } from "../../lib/format";
import { fullScale, needleAngle } from "./gauge";
import { maskedSummary } from "./rows";

interface DialProps {
  label: string;
  value: number;
  /** Shared by the same dial of every strategy, so needles compare. */
  full: number;
}

const ARC = "M14 62 A46 46 0 0 1 106 62";
const TICKS = [-90, -45, 0, 45, 90];

/** A half-circle instrument. The reading is printed under the needle, the scale at its ends. */
function Dial({ label, value, full }: DialProps) {
  const share = Math.min(value / full, 1) * 100;
  return (
    <figure className="dial">
      <svg className="dial__face" viewBox="0 0 120 80" aria-hidden="true">
        <path className="dial__track" d={ARC} />
        {share > 0 && <path className="dial__value" d={ARC} pathLength={100} strokeDasharray={`${share.toFixed(2)} 100`} />}
        {TICKS.map((t) => <line key={t} className="dial__tick" x1={60} x2={60} y1={8} y2={13} transform={`rotate(${String(t)} 60 62)`} />)}
        <line className="dial__needle" x1={60} x2={60} y1={62} y2={22} transform={`rotate(${needleAngle(value, full).toFixed(1)} 60 62)`} />
        <circle className="dial__hub" cx={60} cy={62} r={3.5} />
        <text x={14} y={76} textAnchor="middle">0</text>
        <text x={118} y={76} textAnchor="end">{integer(full)}</text>
      </svg>
      <figcaption className="dial__reading">
        <span className="dial__number">{integer(Math.round(value))}</span>
        <span className="dial__label">{label}</span>
      </figcaption>
    </figure>
  );
}

/** What each strategy does, in one sentence. */
const HOW: Record<Strategy, string> = {
  "fixed-n": "Runs every planned trial. It stops early only at a new safety failure, such as a second refund.",
  sequential: "Compares the old and new agent after every pair of trials, and stops once the answer is clear.",
  "sequential-impact": "Replays the recordings first, skips the tasks that replay unchanged, and tests the rest as Sequential does.",
};

function Facts({ summary, rows, simulated }: { summary: StrategySummary; rows: readonly MutantRow[]; simulated: boolean }) {
  const facts: [string, string][] = [
    ["Mutants caught", `${String(summary.mutants_detected)} of ${String(summary.mutants_total)}`],
    ["False alarms", `${String(summary.false_alarms)} of ${String(summary.nulls_total)}`],
    ["Inconclusive", String(summary.inconclusive)],
    [simulated ? "All tokens (estimated)" : "All tokens", integer(summary.tokens)],
    ["Masked changes", maskedSummary(summary.strategy, rows)],
  ];
  return (
    <dl className="facts">
      {facts.map(([name, value]) => (
        <div key={name} className="facts__row">
          <dt>{name}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

interface GaugesProps {
  strategies: readonly StrategySummary[];
  rows: readonly MutantRow[];
  simulated: boolean;
  shown: Strategy;
}

/** The three strategies side by side: what each decision cost and what it found. */
export function Gauges({ strategies, rows, simulated, shown }: GaugesProps) {
  const trials = fullScale(Math.max(0, ...strategies.map((s) => s.trials)));
  const tokens = fullScale(Math.max(0, ...strategies.map((s) => s.median_tokens_per_decision)));
  return (
    <ul className="gauges">
      {strategies.map((s) => (
        <li key={s.strategy} className={`instrument gauge${s.strategy === shown ? " gauge--shown" : ""}`}>
          <h3 className="gauge__name">{strategyName(s.strategy)}</h3>
          <p className="gauge__how">{HOW[s.strategy]}</p>
          <p className="gauge__shown">{s.strategy === shown ? "Shown on the board" : ""}</p>
          <div className="gauge__dials">
            <Dial label="candidate trials, all changes" value={s.trials} full={trials} />
            <Dial label="median tokens per decision" value={s.median_tokens_per_decision} full={tokens} />
          </div>
          <Facts summary={s} rows={rows} simulated={simulated} />
        </li>
      ))}
    </ul>
  );
}
