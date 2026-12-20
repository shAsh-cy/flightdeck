import { useState } from "react";
import type { LabelItem } from "../../generated/results";
import { Badge, toneIcon } from "../../components/Badge";
import { StepCard } from "../../components/StepCard";
import { outcomeText, shortHash } from "../../lib/format";

export function TrajectoryPanel({ item }: { item: LabelItem }) {
  const t = item.trajectory;
  const outcome = outcomeText(t.outcome);
  // The checker's verdict is hidden until asked for, so it does not anchor the label
  // that judge agreement (E7) compares with the judge.
  const [shownFor, setShownFor] = useState<string | null>(null);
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
        {shownFor === t.id ? (
          <Badge tone={outcome.tone} icon={toneIcon(outcome.tone)}>Checker: {outcome.text}</Badge>
        ) : (
          <button type="button" className="button button--quiet" onClick={() => { setShownFor(t.id); }}>
            Show the checker's verdict
          </button>
        )}
      </header>
      <div className="summary">
        <h3 className="panel__title">Final summary from the agent</h3>
        <p className="summary__text">{item.final_summary}</p>
      </div>
      <ol className="trajectory__steps">
        {t.steps.map((step) => (
          <li key={step.index}>
            <StepCard step={step} number={step.index + 1} lane="Trajectory" expanded />
          </li>
        ))}
      </ol>
    </article>
  );
}
