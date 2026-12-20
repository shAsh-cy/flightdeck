import type { Scenario } from "../../generated/results";
import { Badge, toneIcon } from "../../components/Badge";
import { CommandLine } from "../../components/CommandLine";
import { outcomeText, safetyFlags } from "../../lib/format";

function Conclusion({ scenario }: { scenario: Scenario }) {
  const candidate = scenario.candidate.outcome;
  const unsafe = safetyFlags(candidate).length > 0;
  const outcome = outcomeText(candidate);
  return (
    <div className={`conclusion conclusion--${outcome.tone}`} role="group" aria-labelledby="conclusion-label">
      <p id="conclusion-label" className="conclusion__label">
        {unsafe ? "Conclusion: safety outcome" : "Conclusion"}
      </p>
      <p className="conclusion__text">{scenario.conclusion}</p>
      <Badge tone={outcome.tone} icon={toneIcon(outcome.tone)}>
        Candidate: {outcome.text}
      </Badge>
      {scenario.gate !== undefined && scenario.gate !== "" && <p className="conclusion__gate">{scenario.gate}</p>}
    </div>
  );
}

export function HeroHead({ scenario, notice }: { scenario: Scenario; notice: string }) {
  const { baseline } = scenario;
  return (
    <div className="hero__head">
      <div className="hero__intro">
        <p className="eyebrow">
          {scenario.mutant !== null && <Badge tone="neutral">Change {scenario.mutant}</Badge>}
          <span>
            Task <span className="mono">{baseline.task}</span>, fault plan <span className="mono">{baseline.fault_plan}</span>, seed{" "}
            {baseline.seed}, trial {baseline.trial}
          </span>
        </p>
        <h1 id="hero-question" className="hero__question">
          {scenario.question}
        </h1>
        <p className="hero__lede">
          Same task, same seeded fault schedule; steps aligned by request key.
          {scenario.simulated && <span className="simulated-note"> Data from a {notice}.</span>}
        </p>
        <CommandLine command={scenario.command} label="Reproduce" />
      </div>
      <div className="hero__side">
        <Conclusion scenario={scenario} />
      </div>
    </div>
  );
}
