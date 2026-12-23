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

function SideCard({ lane, step, number }: { lane: "Baseline" | "Candidate"; step: StepView | null; number: number }) {
  const side = lane.toLowerCase();
  if (step === null) {
    return (
      <article className={`side-card side-card--${side} side-card--empty`} aria-label={`${lane}: no step here`}>
        <p className="side-card__lane">{lane}</p>
        <p className="muted">The {side} has no step at this waypoint.</p>
      </article>
    );
  }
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
        <Excerpt name="Request" text={step.request_text} />
        <Excerpt name="Response" text={step.response_text} />
      </dl>
    </article>
  );
}

/** What each side did at the selected waypoint, with the recorded text. */
export function WaypointCards({ waypoint, number }: { waypoint: Waypoint; number: number }) {
  return (
    <section className={`waypoint${waypoint.divergence ? " waypoint--divergence" : ""}`} aria-label={`Waypoint ${String(number)}`}>
      <p className="waypoint__state">
        <Icon name={waypoint.divergence ? "alert" : waypoint.same ? "equal" : "not-equal"} />
        {waypoint.divergence ? `Waypoint ${String(number)}: the runs part here` : waypoint.same ? `Waypoint ${String(number)}: both runs match` : `Waypoint ${String(number)}: the runs differ`}
      </p>
      <div className="waypoint__sides">
        <SideCard lane="Baseline" step={waypoint.base} number={(waypoint.base?.index ?? 0) + 1} />
        <SideCard lane="Candidate" step={waypoint.cand} number={(waypoint.cand?.index ?? 0) + 1} />
      </div>
    </section>
  );
}
