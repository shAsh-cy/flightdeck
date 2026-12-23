import { useState } from "react";
import type { LabelItem, TrajectoryView } from "../../generated/results";
import { Badge, toneIcon } from "../../components/Badge";
import { Icon } from "../../components/Icon";
import { outcomeText, shortHash } from "../../lib/format";
import { Waypoint } from "./Waypoint";

/**
 * The checker's verdict stays out of the page until asked for, so it does not anchor the
 * label that judge agreement (E7) compares with the judge. It closes on the next trajectory.
 */
function Verdict({ trajectory }: { trajectory: TrajectoryView }) {
  const [shownFor, setShownFor] = useState<string | null>(null);
  const open = shownFor === trajectory.id;
  const outcome = outcomeText(trajectory.outcome);
  return (
    <div className="checker-verdict">
      <button type="button" className="button" aria-expanded={open} onClick={() => { setShownFor(open ? null : trajectory.id); }}>
        <Icon name={open ? "chevron-down" : "chevron-right"} />
        {open ? "Hide the checker's verdict" : "Show the checker's verdict"}
      </button>
      {open ? <Badge tone={outcome.tone} icon={toneIcon(outcome.tone)}>Checker: {outcome.text}</Badge> : <span className="hint">Hidden so it does not sway your label.</span>}
    </div>
  );
}

export function TrajectoryPanel({ item }: { item: LabelItem }) {
  const t = item.trajectory;
  return (
    <article className="trajectory" aria-labelledby="trajectory-title">
      <header className="trajectory__head">
        <h2 id="trajectory-title" className="section__title">
          <span className="mono">{t.task}</span> on <span className="mono">{t.subject}</span>
        </h2>
        <p className="params">
          Trajectory <span className="mono">{shortHash(t.id)}</span>, agent <span className="mono">{t.agent}</span>, model{" "}
          <span className="mono">{t.model}</span>, fault plan <span className="mono">{t.fault_plan}</span>, trial {t.trial}
        </p>
      </header>
      <div className="instrument final">
        <h3 className="plate">Final summary from the agent</h3>
        <p className="final__text">{item.final_summary === "" ? "The agent gave no summary." : item.final_summary}</p>
      </div>
      <Verdict trajectory={t} />
      <ol className="track" aria-label="Recorded steps">
        {t.steps.map((step) => <Waypoint key={step.index} step={step} />)}
      </ol>
    </article>
  );
}
