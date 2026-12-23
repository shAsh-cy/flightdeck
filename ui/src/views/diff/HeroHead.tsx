import type { Scenario } from "../../generated/results";
import { rowFaulted } from "../../lib/waypoints";

function ChangePlate({ mutant }: { mutant: string | null }) {
  return <span className="hero__plate">{mutant === null ? "No change" : `Change ${mutant}`}</span>;
}

/** The scenario's title without the change id it may start with: the plate beside it has it. */
export function titleBeside(plate: string | null, title: string): string {
  const text = plate === null ? title : title.replace(`${plate}: `, "");
  // A sentence starts with a capital; an identifier such as get_refund_status stays as it is.
  return /^[a-z]+(?:\s|$)/.test(text) ? text.charAt(0).toUpperCase() + text.slice(1) : text;
}

/** What is being compared: one question, one line of context, and the key to the map. */
export function HeroHead({ scenario, notice }: { scenario: Scenario; notice: string }) {
  const changed = scenario.mutant === null ? "Candidate: the same agent, replayed" : `Candidate: the same agent with change ${scenario.mutant}`;
  const faulted = scenario.alignment.some((_, row) => rowFaulted(scenario, row));
  return (
    <header className="hero__head">
      <h1 id="hero-question" className="hero__question">{scenario.question}</h1>
      <p className="hero__lede">
        <ChangePlate mutant={scenario.mutant} /> {titleBeside(scenario.mutant, scenario.title)}.
        {scenario.simulated && <span className="simulated-note"> Data from a {notice}.</span>}
      </p>
      <div className="map-key">
        <p>Two runs of one agent, same task, same planned faults.</p>
        <ul className="map-key__list" aria-label="Key to the map">
          <li className="map-key__item map-key__item--baseline">Baseline: the agent as recorded</li>
          <li className="map-key__item map-key__item--candidate">{changed}</li>
          {faulted && <li className="map-key__item map-key__item--fault">Fault injected by Flightdeck</li>}
        </ul>
      </div>
    </header>
  );
}
