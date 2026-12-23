import type { ScenarioIndexEntry } from "../../generated/results";
import { hrefFor } from "../../lib/routing";

/** "pagination-stopped-early" as "Pagination stopped early"; "change-m02" as "Change M02". */
export function shortName(id: string): string {
  const words = id.replaceAll("-", " ").replace(/\bm(\d+)\b/, "M$1");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** The curated scenarios, and the open one when it was reached from a gate row. */
export function ScenarioSwitcher({ entries, current }: { entries: readonly ScenarioIndexEntry[]; current: string }) {
  const shown = entries.filter((e) => e.curated !== false || e.id === current);
  return (
    <nav className="switcher" aria-label="Scenarios">
      <span className="switcher__label" aria-hidden="true">Scenario</span>
      <ul className="switcher__list">
        {shown.map((entry) => (
          <li key={entry.id}>
            <a className="switcher__item" href={hrefFor("diff", entry.id)} title={entry.title} aria-current={entry.id === current ? "page" : undefined}>
              {shortName(entry.id)}<span className="sr-only">: {entry.title}</span>
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
