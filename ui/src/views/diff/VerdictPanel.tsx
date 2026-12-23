import type { GateReport, Scenario } from "../../generated/results";
import { Badge, toneIcon } from "../../components/Badge";
import { integer, outcomeText, strategyName } from "../../lib/format";
import { hrefFor } from "../../lib/routing";
import type { Resource } from "../../lib/useResource";
import { verdictOf, verdictWords, type StrategyTrials } from "../../lib/verdict";

/** What a decision means for a change that is known to be harmful, and for one that is not. */
const ON_CHANGE = { regression: "caught", pass: "missed", inconclusive: "undecided", error: "error" } as const;
const ON_NULL = { regression: "false alarm", pass: "passed", inconclusive: "undecided", error: "error" } as const;

/** While the gate's file is not there, nothing is said about its decision. */
const UNREAD = { loading: "Loading the gate decision", error: "Could not load the gate decision" } as const;

interface Bar {
  name: string;
  value: number;
  note: string;
  tone: string;
}

/** Bars from zero on one scale, each with its number in words. */
function Bars({ title, unit, bars }: { title: string; unit: string; bars: Bar[] }) {
  const longest = Math.max(...bars.map((bar) => bar.value), 1);
  return (
    <div className="bars">
      <h3 className="bars__title">{title}</h3>
      <ul className="bars__list">
        {bars.map((bar) => (
          <li key={bar.name} className="bars__row">
            <span className="bars__name">{bar.name}</span>
            <span className="bars__rail" aria-hidden="true">
              <span className={`bars__fill bars__fill--${bar.tone}`} style={{ transform: `scaleX(${(bar.value / longest).toFixed(4)})` }} />
            </span>
            <span className="bars__value">{integer(bar.value)} <span className="bars__note">{bar.note === "" ? unit : bar.note}</span></span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function TrialBars({ trials, harmless }: { trials: readonly StrategyTrials[]; harmless: boolean }) {
  const words = harmless ? ON_NULL : ON_CHANGE;
  const tone = (t: StrategyTrials) => (t.decision === "regression" ? "bad" : harmless ? "good" : "warn");
  const bars = trials.map((t) => ({ name: strategyName(t.strategy), value: t.trials, note: words[t.decision], tone: tone(t) }));
  return <Bars title="Candidate trials until the decision" unit="trials" bars={bars} />;
}

function TokenBars({ scenario }: { scenario: Scenario }) {
  const bars = [
    { name: "Recorded run", value: scenario.baseline.tokens, note: "", tone: "accent" },
    { name: "Replay", value: scenario.candidate.tokens, note: "", tone: "good" },
  ];
  return <Bars title="Model tokens spent" unit="tokens" bars={bars} />;
}

function decided(scenario: Scenario): string {
  return scenario.mutant === null ? "Result of the replay" : `Gate decision on change ${scenario.mutant}`;
}

/** How the flight ends: the gate's decision and what it cost to reach it. */
export function VerdictPanel({ scenario, gate, delay }: { scenario: Scenario; gate: Resource<GateReport>; delay: number }) {
  const outcome = outcomeText(scenario.candidate.outcome);
  const unread = scenario.mutant === null || gate.status === "ready" ? null : gate.status;
  const verdict = verdictOf(scenario, gate.status === "ready" ? gate.data : null);
  const words = verdictWords(verdict);
  return (
    <section className={`ending ending--${unread === null ? words.tone : "neutral"}`} aria-labelledby="verdict-title">
      <p className="ending__plate">{decided(scenario)}</p>
      <div className="ending__body" style={{ animationDelay: `${String(Math.round(delay))}ms` }}>
        <h2 id="verdict-title" className="ending__title">
          {unread === null ? <><strong>{words.lead}</strong> {words.rest}</> : UNREAD[unread]}
        </h2>
        <p className="ending__text">{scenario.conclusion}</p>
        <Badge tone={outcome.tone} icon={toneIcon(outcome.tone)}>Candidate: {outcome.text}</Badge>
        {verdict.trials.length > 0 && <TrialBars trials={verdict.trials} harmless={verdict.kind === "cleared" || verdict.kind === "false-alarm"} />}
        {scenario.mutant === null && <TokenBars scenario={scenario} />}
        {verdict.kind === "missed" && <a className="ending__link" href={hrefFor("gate")}>Read the recorded decision on this miss</a>}
      </div>
    </section>
  );
}
