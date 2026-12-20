import type { StepKind, StepView } from "../generated/results";
import { Badge } from "./Badge";
import { Icon, type IconName } from "./Icon";

const KINDS: Record<StepKind, { icon: IconName; text: string }> = {
  model_call: { icon: "circle", text: "Model call" },
  tool_call: { icon: "square", text: "Tool call" },
  notification: { icon: "triangle", text: "Notification" },
  other: { icon: "diamond", text: "Other" },
};

export function KindLabel({ kind }: { kind: StepKind }) {
  const { icon, text } = KINDS[kind];
  return (
    <span className={`kind kind--${kind}`}>
      <Icon name={icon} />
      {text}
    </span>
  );
}

function StatusBadge({ step }: { step: StepView }) {
  if (step.status === "error") return <Badge tone="bad" icon="cross">Error</Badge>;
  if (step.status === "fault" && (step.faults ?? []).length === 0) return <Badge tone="fault" icon="fault">Fault</Badge>;
  return null;
}

function FaultBadges({ step }: { step: StepView }) {
  return (step.faults ?? []).map((fault, i) => (
    <Badge key={`${fault.operator}-${String(i)}`} tone="fault" icon="fault">
      Injected fault <span className="mono">{fault.operator}</span>
    </Badge>
  ));
}

function StepDetail({ step, timeShown }: { step: StepView; timeShown: boolean }) {
  return (
    <dl className="step__detail">
      <dt>Request</dt>
      <dd className="step__text">{step.request_text}</dd>
      <dt>Response</dt>
      <dd className="step__text">{step.response_text}</dd>
      {(step.faults ?? []).map((fault, i) => (
        <div key={`${fault.operator}-${String(i)}`} className="step__fault">
          <dt>Fault</dt>
          <dd>
            <span className="mono">{fault.operator}</span> on {fault.channel} target <span className="mono">{fault.target}</span>
            {fault.params_text !== "" && <> ({fault.params_text})</>}
          </dd>
        </div>
      ))}
      {!timeShown && (
        <>
          <dt>Sent at</dt>
          <dd>{step.vt_ms ?? 0} ms virtual time</dd>
        </>
      )}
      <dt>Request key</dt>
      <dd className="mono">{step.key}</dd>
    </dl>
  );
}

interface StepCardProps {
  step: StepView;
  /** The step number shown, from 1: the alignment row in a diff, as the narration counts. */
  number: number;
  /** Show the virtual send time: set where the two sides were sent at different times. */
  showTime?: boolean;
  lane: string;
  expanded: boolean;
  onSelect?: (() => void) | undefined;
}

/** One recorded step. Recorded text is rendered as text only. */
export function StepCard({ step, number, lane, expanded, onSelect, showTime }: StepCardProps) {
  const heading = (
    <>
      <span className="sr-only">{lane} </span>
      <span className="step__index">Step {number}</span> <span className="step__title mono">{step.title}</span>
    </>
  );
  return (
    <article className={`step step--${step.status}${expanded && onSelect !== undefined ? " step--selected" : ""}`} aria-label={`${lane} step ${String(number)}, ${step.title}`}>
      <span className="step__lane" aria-hidden="true">{lane}</span>
      <div className="step__head">
        {onSelect === undefined ? <span className="step__name">{heading}</span> : (
          <button type="button" className="step__name step__select" aria-expanded={expanded} onClick={onSelect}>
            {heading}
          </button>
        )}
        <KindLabel kind={step.kind} />
        <StatusBadge step={step} />
        <FaultBadges step={step} />
      </div>
      {showTime === true && <p className="step__time">Sent at {step.vt_ms ?? 0} ms virtual time</p>}
      {expanded ? <StepDetail step={step} timeShown={showTime === true} /> : <p className="step__summary">{step.response_text}</p>}
    </article>
  );
}

export function EmptySlot({ lane }: { lane: string }) {
  return (
    <div className="slot">
      <span className="step__lane" aria-hidden="true">{lane}</span>
      <span>No step in the {lane.toLowerCase()}</span>
    </div>
  );
}
