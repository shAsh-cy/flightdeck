import type { Strategy } from "../../generated/results";
import { Badge, toneIcon } from "../../components/Badge";
import { hrefFor } from "../../lib/routing";
import { integer, STRATEGY_ORDER, strategyName } from "../../lib/format";
import { decisionText, missText, noScenarioText, scenarioOf, type ChangeGroup } from "./rows";

function StrategyCells({ group, strategy }: { group: ChangeGroup; strategy: Strategy }) {
  const row = group.byStrategy[strategy];
  if (row === undefined) {
    return (
      <td colSpan={3} className="muted" data-label={strategyName(strategy)}>
        not run
      </td>
    );
  }
  const decision = decisionText(row);
  return (
    <>
      <td className="cell-decision" data-label={`${strategyName(strategy)} decision`}>
        <Badge tone={decision.tone} icon={toneIcon(decision.tone)}>{decision.text}</Badge>
        {!row.prediction_held && <span className="cell-sub">predicted {row.prediction}</span>}
      </td>
      <td className="num" data-label={`${strategyName(strategy)} trials`}>{integer(row.trials)}</td>
      <td className="num" data-label={`${strategyName(strategy)} tokens`}>{integer(row.tokens)}</td>
    </>
  );
}

function ChangeCell({ group }: { group: ChangeGroup }) {
  const miss = missText(group);
  return (
    <th scope="row" className="cell-change">
      <span className="mono change-id">{group.id}</span> {group.first.description}
      <span className="cell-sub">
        {group.first.subject}; expected: {group.first.expected_failure}; predicted: {group.first.prediction}
      </span>
      {miss !== "" && <span className="cell-sub cell-miss">{miss}</span>}
      {group.first.note !== "" && (
        <details className="cell-note">
          <summary>Reasoning written before the run</summary>
          <p>{group.first.note}</p>
        </details>
      )}
    </th>
  );
}

function ScenarioCell({ group }: { group: ChangeGroup }) {
  const scenario = scenarioOf(group);
  return (
    <td className="cell-link" data-label="Scenario">
      {scenario === null ? (
        <span className="muted">{noScenarioText(group)}</span>
      ) : (
        <a href={hrefFor("diff", scenario)} aria-label={`Open diff for ${group.id}`}>
          Open diff
        </a>
      )}
    </td>
  );
}

function Head({ strategies }: { strategies: readonly Strategy[] }) {
  return (
    <thead>
      <tr>
        <th scope="col" rowSpan={2}>Change</th>
        {strategies.map((s) => (
          <th key={s} scope="colgroup" colSpan={3} className="group-head">{strategyName(s)}</th>
        ))}
        <th scope="col" rowSpan={2}>Scenario</th>
      </tr>
      <tr>
        {strategies.map((s) => (
          <SubHeads key={s} />
        ))}
      </tr>
    </thead>
  );
}

function SubHeads() {
  return (
    <>
      <th scope="col">Decision</th>
      <th scope="col" className="num">Trials</th>
      <th scope="col" className="num">Tokens</th>
    </>
  );
}

export function ChangeTable({ caption, groups }: { caption: string; groups: readonly ChangeGroup[] }) {
  return (
    <div className="table-wrap" role="region" aria-label={caption} tabIndex={0}>
      <table className="table table--changes table--stack">
        <caption>{caption}</caption>
        <Head strategies={STRATEGY_ORDER} />
        <tbody>
          {groups.map((group) => (
            <tr key={group.id}>
              <ChangeCell group={group} />
              {STRATEGY_ORDER.map((s) => <StrategyCells key={s} group={group} strategy={s} />)}
              <ScenarioCell group={group} />
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
