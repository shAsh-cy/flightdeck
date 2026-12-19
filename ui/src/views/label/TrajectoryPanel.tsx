import type { LabelItem } from "../../generated/results";
import { Badge, toneIcon } from "../../components/Badge";
import { StepCard } from "../../components/StepCard";
import { outcomeText, shortHash } from "../../lib/format";

export function TrajectoryPanel({ item }: { item: LabelItem }) {
  const t = item.trajectory;
  const outcome = outcomeText(t.outcome);
  return (
    <article className="trajectory" aria-labelledby="trajectory-title">
      <header className="trajectory__head">
        <h2 id="trajectory-title" className="section__title">
          <span className="mono">{t.task}</span> on <span className="mono">{t.subject}</span>
        </h2>
        <p className="muted">
          Trajectory <span className="mono">{shortHash(t.id)}</span>, agent {t.agent}, model {t.model}, fault plan{" "}
          <span className="mono">{t.fault_plan}</span>, trial {t.trial}
        </p>
        <Badge tone={outcome.tone} icon={toneIcon(outcome.tone)}>Checker: {outcome.text}</Badge>
      </header>
      <div className="summary">
        <h3 className="panel__title">Final summary from the agent</h3>
        <p className="summary__text">{item.final_summary}</p>
      </div>
      <ol className="trajectory__steps">
        {t.steps.map((step) => (
          <li key={step.index}>
            <StepCard step={step} lane="Trajectory" expanded />
          </li>
        ))}
      </ol>
    </article>
  );
}
