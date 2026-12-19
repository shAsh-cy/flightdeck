import type { TrajectoryView } from "../../generated/results";
import { Badge, toneIcon } from "../../components/Badge";
import { integer, outcomeText } from "../../lib/format";

export function LaneHead({ lane, trajectory }: { lane: string; trajectory: TrajectoryView }) {
  const outcome = outcomeText(trajectory.outcome);
  return (
    <div className="lane-head">
      <p className="lane-head__name">
        {lane} <span className="lane-head__agent">{trajectory.agent}</span>
      </p>
      <Badge tone={outcome.tone} icon={toneIcon(outcome.tone)}>
        {outcome.text}
      </Badge>
      <p className="lane-head__meta">
        {trajectory.steps.length} steps, {integer(trajectory.tokens)} tokens
        {trajectory.simulated ? " (estimated, simulated model)" : ""}
      </p>
    </div>
  );
}
