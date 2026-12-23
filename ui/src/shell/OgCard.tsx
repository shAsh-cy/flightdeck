import type { Evidence, EvidenceItem } from "../generated/results";
import { SimulatedNotice } from "../components/SimulatedNotice";
import type { Resource } from "../lib/useResource";
import { AttitudeMark } from "./AttitudeMark";

/** "10 of 15 (strategy), more" reads as a figure and the words that qualify it. */
export function splitReading(value: string): { figure: string; rest: string } {
  const match = /^(\d+ of \d+)\s*(.*)$/.exec(value);
  return match === null ? { figure: value, rest: "" } : { figure: match[1] ?? value, rest: match[2] ?? "" };
}

function Reading({ item }: { item: EvidenceItem }) {
  const { figure, rest } = splitReading(item.value);
  return (
    <li className="og__reading">
      <p className="plate">{item.label}</p>
      <p className="og__figure">{figure}</p>
      <p className="og__rest">{rest === "" ? item.detail : rest}</p>
    </li>
  );
}

/** A drawing of the idea, not of a recorded run: two tracks on one route that part at a fault. */
function Tracks() {
  return (
    <svg className="og__map" viewBox="0 0 520 470" aria-hidden="true">
      {[70, 140, 210].map((r) => <circle key={r} className="og__ring" cx="250" cy="240" r={r} />)}
      <path className="og__ring" d="M20 240h480M250 20v440" />
      <path className="og__baseline" d="M56 392L146 322L250 240L352 176L452 92" />
      <path className="og__candidate" d="M250 240L330 268L424 352" />
      {[[56, 392], [146, 322], [352, 176], [452, 92]].map(([x, y]) => <circle key={x} className="og__waypoint" cx={x} cy={y} r="7" />)}
      <path className="og__waypoint og__waypoint--candidate" d="M330 259l9 9-9 9-9-9z" />
      <path className="og__fault" d="M250 224l16 28h-32z" />
      <path className="og__end" d="M412 340l24 24M436 340l-24 24" />
      <text x="436" y="68" className="og__label" textAnchor="end">Baseline</text>
      <text x="230" y="216" className="og__label og__label--fault" textAnchor="end">Injected fault</text>
      <text x="500" y="398" className="og__label og__label--end" textAnchor="end">Candidate: regression</text>
    </svg>
  );
}

/** The 1200 by 630 preview image, photographed from #/og by tests/e2e/meta.spec.ts. */
export function OgCard({ evidence, notice }: { evidence: Resource<Evidence>; notice: string }) {
  const items = evidence.status === "ready" ? evidence.data.items.slice(0, 2) : [];
  return (
    <main className="og" data-ready={evidence.status === "ready" ? "" : undefined}>
      <div className="og__words">
        <p className="og__brand"><AttitudeMark /> Flightdeck</p>
        <h1 className="og__title">Regression gate for tool-using LLM agents</h1>
        <ul className="og__readings">{items.map((item) => <Reading key={item.id} item={item} />)}</ul>
        {items.some((item) => item.simulated) && <SimulatedNotice notice={notice} />}
      </div>
      <Tracks />
    </main>
  );
}
