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

function StepDetail({ step }: { step: StepView }) {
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
      <dt>Request key</dt>
      <dd className="mono">{step.key}</dd>
    </dl>
  );
}

interface StepCardProps {
  step: StepView;
  lane: string;
  expanded: boolean;
  onSelect?: (() => void) | undefined;
}

/** One recorded step. Recorded text is rendered as text only. */
export function StepCard({ step, lane, expanded, onSelect }: StepCardProps) {
  const heading = (
    <>
      <span className="sr-only">{lane} </span>
      <span className="step__index">#{step.index}</span> <span className="step__title mono">{step.title}</span>
    </>
  );
  return (
    <article className={`step step--${step.status}${expanded && onSelect !== undefined ? " step--selected" : ""}`} aria-label={`${lane} step ${String(step.index)}, ${step.title}`}>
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
      {expanded ? <StepDetail step={step} /> : <p className="step__summary">{step.response_text}</p>}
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
