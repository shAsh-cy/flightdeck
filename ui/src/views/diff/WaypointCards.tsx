import type { StepView } from "../../generated/results";
import { Badge } from "../../components/Badge";
import { Icon } from "../../components/Icon";
import { KindLabel } from "../../components/StepCard";
import { operatorWords, type Waypoint } from "../../lib/waypoints";

function Faults({ step }: { step: StepView }) {
  return (step.faults ?? []).map((fault, i) => (
    <Badge key={`${fault.operator}-${String(i)}`} tone="fault" icon="fault">Injected: {operatorWords(fault.operator)}</Badge>
  ));
}

function Excerpt({ name, text }: { name: string; text: string }) {
  return (
    <>
      <dt>{name}</dt>
      <dd className="mono">{text === "" ? "empty" : text}</dd>
    </>
  );
}

interface SideCardProps {
  lane: "Baseline" | "Candidate";
  step: StepView | null;
  /** Show the virtual send time: set where the two sides sent the step at different times. */
  showTime: boolean;
}

function SideCard({ lane, step, showTime }: SideCardProps) {
  const side = lane.toLowerCase();
  if (step === null) {
    return (
      <article className={`side-card side-card--${side} side-card--empty`} aria-label={`${lane}: no step here`}>
        <p className="side-card__lane">{lane}</p>
        <p className="muted">The {side} has no step at this waypoint.</p>
      </article>
    );
  }
  const number = step.index + 1;
  return (
    <article className={`side-card side-card--${side}`} aria-label={`${lane} at this waypoint: step ${String(number)}, ${step.title}`}>
      <p className="side-card__head">
        <span className="side-card__lane">{lane}</span>
        <span>Step {number}</span>
        <strong className="mono">{step.title}</strong>
        <KindLabel kind={step.kind} />
        <Faults step={step} />
      </p>
      <dl className="side-card__text">
        {showTime && <Excerpt name="Sent at" text={`${String(step.vt_ms ?? 0)} ms virtual time`} />}
        <Excerpt name="Request" text={step.request_text} />
        <Excerpt name="Response" text={step.response_text} />
      </dl>
    </article>
  );
}

/** Whether the two sides sent this step at different virtual times: one of them waited. */
function sentApart({ base, cand }: Waypoint): boolean {
  return base !== null && cand !== null && (base.vt_ms ?? 0) !== (cand.vt_ms ?? 0);
}

/** What each side did at the selected waypoint, with the recorded text. */
export function WaypointCards({ waypoint, number }: { waypoint: Waypoint; number: number }) {
  const showTime = sentApart(waypoint);
  return (
    <section className={`hero-cards${waypoint.divergence ? " hero-cards--divergence" : ""}`} aria-label={`Waypoint ${String(number)}`}>
      <p className="hero-cards__state">
        <Icon name={waypoint.divergence ? "alert" : waypoint.same ? "equal" : "not-equal"} />
        {waypoint.divergence ? `Waypoint ${String(number)}: the runs part here` : waypoint.same ? `Waypoint ${String(number)}: both runs match` : `Waypoint ${String(number)}: the runs differ`}
      </p>
      <div className="hero-cards__sides">
        <SideCard lane="Baseline" step={waypoint.base} showTime={showTime} />
        <SideCard lane="Candidate" step={waypoint.cand} showTime={showTime} />
      </div>
    </section>
  );
}
