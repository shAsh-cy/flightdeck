import type { Evidence, EvidenceItem as Item } from "../generated/results";
import type { Resource } from "../lib/useResource";
import { parseCount } from "../views/diff/particles";
import { ParticleNumber } from "../views/diff/ParticleNumber";
import { Badge } from "./Badge";
import { CommandLine } from "./CommandLine";
import { SimulatedNotice } from "./SimulatedNotice";

function StatusBadges({ item }: { item: Item }) {
  return (
    <span className="evidence__badges">
      {item.status === "not_run" && <Badge tone="warn" icon="clock">Not run</Badge>}
      {item.status === "smoke" && <Badge tone="warn" icon="alert">Pipeline check, not a result</Badge>}
      {item.simulated && <Badge tone="neutral" icon="diamond">Simulated model</Badge>}
    </span>
  );
}

const REPLAY_FIDELITY = "replay-fidelity";
/** A longer value is several readings in a sentence and is set as text, not as a headline. */
const HEADLINE = 16;

export function EvidenceItem({ item }: { item: Item }) {
  const replayed = item.id === REPLAY_FIDELITY ? parseCount(item.value) : null;
  return (
    <li className={`evidence__item evidence__item--${item.status}`}>
      <p className="evidence__label">{item.label}</p>
      {replayed !== null && replayed.done > 0 && <ParticleNumber key={replayed.done} count={replayed.done} />}
      <p className={`evidence__value${item.value.length > HEADLINE ? " evidence__value--sentence" : ""}`}>{item.value}</p>
      <StatusBadges item={item} />
      <p className="evidence__detail">{item.detail}</p>
      <CommandLine command={item.command} label={item.status === "not_run" ? "Run it" : "Reproduce"} />
    </li>
  );
}

interface EvidenceStripProps {
  resource: Resource<Evidence>;
  retry: () => void;
  /** The simulated-model notice from meta.json, shown when an item is simulated. */
  notice?: string | null;
}

/** The four pieces of evidence, each with the command that reproduces it. Shown on every view. */
export function EvidenceStrip({ resource, retry, notice = null }: EvidenceStripProps) {
  const simulated = resource.status === "ready" && resource.data.items.some((item) => item.simulated);
  return (
    <section className="evidence" aria-labelledby="evidence-title">
      <h2 id="evidence-title" className="evidence__title">Evidence</h2>
      {simulated && notice !== null && <SimulatedNotice notice={`Items marked Simulated model are from the ${notice}.`} />}
      <EvidenceBody resource={resource} retry={retry} />
    </section>
  );
}

function EvidenceBody({ resource, retry }: Omit<EvidenceStripProps, "notice">) {
  if (resource.status === "loading") return <p className="muted" role="status">Loading evidence</p>;
  if (resource.status === "error") {
    return (
      <p className="evidence__error" role="alert">
        Could not load evidence: <code>{resource.error.url}</code>, {resource.error.message}.{" "}
        <button type="button" className="button button--quiet" onClick={retry}>Try again</button>
      </p>
    );
  }
  if (resource.data.items.length === 0) return <p className="muted">No evidence has been generated yet.</p>;
  return (
    <ul className="evidence__list">
      {resource.data.items.map((item) => <EvidenceItem key={item.id} item={item} />)}
    </ul>
  );
}
