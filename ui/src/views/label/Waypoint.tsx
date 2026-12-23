import type { FaultMark, StepView } from "../../generated/results";
import { Badge } from "../../components/Badge";
import { KindLabel } from "../../components/StepCard";

function Fault({ fault }: { fault: FaultMark }) {
  return (
    <p className="track-step__fault">
      <Badge tone="fault" icon="fault">Injected fault</Badge>{" "}
      <span>
        <span className="mono">{fault.operator}</span> on {fault.channel} target <span className="mono">{fault.target}</span>
        {fault.params_text !== "" && <> ({fault.params_text})</>}
      </span>
    </p>
  );
}

function Recorded({ name, text }: { name: string; text: string }) {
  if (text === "") return null;
  return (
    <div className="track-step__part">
      <dt>{name}</dt>
      <dd>{text}</dd>
    </div>
  );
}

/** One step of the trajectory to label: what was sent, what came back, what was injected. Text only, never markup. */
export function Waypoint({ step }: { step: StepView }) {
  const faults = step.faults ?? [];
  return (
    <li className={`track-step track-step--${step.status}`}>
      <p className="track-step__head">
        <span className="track-step__number">{step.index + 1}</span>
        <span className="track-step__title mono">{step.title}</span>
        <KindLabel kind={step.kind} />
        {step.status === "error" && <Badge tone="bad" icon="cross">Error</Badge>}
        {step.status === "fault" && faults.length === 0 && <Badge tone="fault" icon="fault">Fault</Badge>}
      </p>
      {faults.map((fault, i) => <Fault key={`${fault.operator}-${String(i)}`} fault={fault} />)}
      <dl className="track-step__detail">
        <Recorded name="Request" text={step.request_text} />
        <Recorded name="Response" text={step.response_text} />
      </dl>
    </li>
  );
}
