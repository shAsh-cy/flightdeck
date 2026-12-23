import { useState } from "react";
import type { MutantRow, Strategy } from "../../generated/results";
import { Icon } from "../../components/Icon";
import { strategyName } from "../../lib/format";
import { hrefFor } from "../../lib/routing";
import { ChangeDetail } from "./ChangeDetail";
import { Flap, NumberFlap, StatusFlap } from "./Flap";
import { missText, noDiffReason, scenarioOf, statusOf, zeroText, type ChangeGroup } from "./rows";
import { useSettle } from "./useSettle";

export const MUTANTS_DOC = "https://github.com/shAsh-cy/flightdeck/blob/main/docs/MUTANTS.md#misses-and-their-decisions";

const COLUMNS = ["Id", "Change", "Subject", "Status", "Trials", "Tokens"] as const;

interface BoardProps {
  strategy: Strategy;
  strategies: readonly Strategy[];
  mutants: readonly ChangeGroup[];
  nulls: readonly ChangeGroup[];
}

/** Every change on one split-flap board, for one strategy at a time so it never outgrows the screen. */
export function Board({ strategy, strategies, mutants, nulls }: BoardProps) {
  return (
    <div className="board" data-fps="board">
      <table className="board__table table--changes">
        <caption className="sr-only">Every change under the strategy {strategyName(strategy)}: status, trials and tokens</caption>
        <thead>
          <tr>
            {COLUMNS.map((c) => <th key={c} scope="col" className={c === "Trials" || c === "Tokens" ? "board__num" : undefined}>{c}</th>)}
          </tr>
        </thead>
        <BoardGroup title="Mutants: should be caught" empty="No mutants in this report." groups={mutants} strategy={strategy} strategies={strategies} />
        <BoardGroup title="Null changes: should pass" empty="No null changes in this report." groups={nulls} strategy={strategy} strategies={strategies} />
      </table>
    </div>
  );
}

interface GroupProps {
  title: string;
  empty: string;
  groups: readonly ChangeGroup[];
  strategy: Strategy;
  strategies: readonly Strategy[];
}

function BoardGroup({ title, empty, groups, strategy, strategies }: GroupProps) {
  const ref = useSettle<HTMLTableSectionElement>();
  return (
    <tbody ref={ref} data-flaps="wait">
      <tr className="board__group">
        <th scope="rowgroup" colSpan={COLUMNS.length}>{title}</th>
      </tr>
      {groups.length === 0 && <tr className="board__empty"><td colSpan={COLUMNS.length}>{empty}</td></tr>}
      {groups.map((group, i) => <BoardRow key={group.id} group={group} index={i} strategy={strategy} strategies={strategies} />)}
    </tbody>
  );
}

/** Rows whose tiles settle: about a screen of them. The rows below are settled when they are scrolled to. */
const MOVING_ROWS = 8;

function BoardRow({ group, index, strategy, strategies }: { group: ChangeGroup; index: number; strategy: Strategy; strategies: readonly Strategy[] }) {
  const [open, setOpen] = useState(false);
  const row = group.byStrategy[strategy];
  const order = index < MOVING_ROWS ? index : null;
  const detailId = `detail-${group.id}`;
  return (
    <>
      <tr className="board__row">
        <th scope="row" className="board__id"><Flap>{group.id}</Flap></th>
        <td className="board__change">
          <p className="board__text">{group.first.description}</p>
          <RowNotes group={group} row={row} />
          <p className="board__actions">
            <button type="button" className="board__toggle" aria-expanded={open} aria-controls={open ? detailId : undefined} aria-label={`Details for ${group.id}`} onClick={() => { setOpen(!open); }}>
              <Icon name={open ? "chevron-down" : "chevron-right"} /> Details
            </button>
            <RowLinks group={group} row={row} />
          </p>
        </td>
        <td className="board__subject" data-label="Subject"><Flap>{group.first.subject}</Flap></td>
        {row === undefined ? <td colSpan={3} className="board__none" data-label="Status">not run</td> : <ResultCells row={row} order={order} />}
      </tr>
      {open && (
        <tr className="board__detail" id={detailId}>
          <td colSpan={COLUMNS.length}><ChangeDetail group={group} strategies={strategies} /></td>
        </tr>
      )}
    </>
  );
}

/** Only the three results move: they are what changes with the strategy. */
function ResultCells({ row, order }: { row: MutantRow; order: number | null }) {
  const after = (tiles: number) => (order === null ? null : order + tiles);
  return (
    <>
      <td className="board__status" data-label="Status"><StatusFlap status={statusOf(row)} order={after(0)} /></td>
      <td className="board__num" data-label="Trials"><NumberFlap value={row.trials} order={after(1)} /></td>
      <td className="board__num" data-label="Tokens"><NumberFlap value={row.tokens} order={after(2)} /></td>
    </>
  );
}

/** Written reasons for what is unusual in the row: a miss, a zero, a decision that beat the prediction, no diff. */
function RowNotes({ group, row }: { group: ChangeGroup; row: MutantRow | undefined }) {
  const notes = [
    row === undefined ? "" : missText(row),
    row === undefined ? "" : zeroText(row),
    row === undefined || row.prediction_held ? "" : `Predicted ${row.prediction}, decided ${row.decision}.`,
    scenarioOf(group) === null ? noDiffReason(group) : "",
  ].filter((text) => text !== "");
  return notes.map((text) => <p key={text} className="board__note">{text}</p>);
}

function RowLinks({ group, row }: { group: ChangeGroup; row: MutantRow | undefined }) {
  const scenario = scenarioOf(group);
  return (
    <>
      {scenario !== null && <a href={hrefFor("diff", scenario)} aria-label={`Open diff for ${group.id}`}>Open diff</a>}
      {row !== undefined && statusOf(row).id === "missed" && (
        <a href={MUTANTS_DOC} aria-label={`Recorded decision for ${group.id} in docs/MUTANTS.md`}>Recorded decision</a>
      )}
    </>
  );
}
