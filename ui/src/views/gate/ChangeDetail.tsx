import type { Strategy } from "../../generated/results";
import { DataTable } from "../../components/DataTable";
import { integer, strategyName } from "../../lib/format";
import { StatusWord } from "./Flap";
import { auditsMasking, statusOf, type ChangeGroup } from "./rows";

const HEADERS = ["Strategy", "Status", "Trials", "Tokens", "Prediction held", "Tasks passed on replay alone", "Masked change"];

function cells(group: ChangeGroup, strategy: Strategy) {
  const row = group.byStrategy[strategy];
  if (row === undefined) return [strategyName(strategy), "not run", "", "", "", "", ""];
  const audited = auditsMasking(strategy);
  return [
    strategyName(strategy),
    <StatusWord key="status" status={statusOf(row)} />,
    integer(row.trials),
    integer(row.tokens),
    row.prediction_held ? "yes" : "no",
    audited ? row.tasks_replayed_clean : "not used",
    audited ? (row.masked ? "yes" : "no") : "not audited",
  ];
}

/** The note keeps its line breaks from the source file; only the resolution line starts a paragraph. */
function paragraphs(note: string): string[] {
  return note.split(/\n(?=resolution:)/).map((p) => p.trim()).filter((p) => p !== "");
}

/** Everything the report knows about one change: each strategy's decision, the prediction and its reasoning. */
export function ChangeDetail({ group, strategies }: { group: ChangeGroup; strategies: readonly Strategy[] }) {
  const { expected_failure, prediction, note } = group.first;
  return (
    <div className="detail">
      <p className="detail__facts">
        <span><strong>Expected failure:</strong> {expected_failure}</span>
        <span><strong>Predicted decision:</strong> {prediction}</span>
      </p>
      <DataTable
        caption={`${group.id} under each strategy`}
        headers={HEADERS}
        numeric={[2, 3]}
        rowKeys={strategies}
        rows={strategies.map((s) => cells(group, s))}
      />
      {note !== "" && (
        <div className="detail__note">
          <h4 className="plate">Reasoning written before the run</h4>
          {paragraphs(note).map((p) => <p key={p}>{p}</p>)}
        </div>
      )}
    </div>
  );
}
