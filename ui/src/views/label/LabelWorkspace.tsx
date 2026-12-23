import { useEffect, useState } from "react";
import type { LabelSet } from "../../generated/results";
import { StatePanel } from "../../components/StatePanel";
import { directionOf, ignoreShortcut } from "../../lib/keys";
import { parseEntries, serialise, toEntries } from "../../lib/labels";
import { LabelControls } from "./LabelControls";
import { TrajectoryPanel } from "./TrajectoryPanel";
import { downloadText } from "./transfer";
import { Transfer, type TransferMessage } from "./Transfer";
import { useLabelStore, type LabelStore } from "./useLabelStore";

function useLabelKeys(set: LabelSet, onMove: (delta: number) => void, onLabel: (value: string) => void): void {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (ignoreShortcut(event)) return;
      const direction = directionOf(event.key);
      const value = /^[1-9]$/.test(event.key) ? set.label_values[Number(event.key) - 1] : undefined;
      if (direction === null && value === undefined) return;
      event.preventDefault();
      if (direction !== null) onMove(direction === "next" ? 1 : -1);
      if (value !== undefined) onLabel(value);
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [set, onMove, onLabel]);
}

function importFile(store: LabelStore, values: readonly string[], file: File, report: (m: TransferMessage) => void): void {
  file.text().then(
    (text) => {
      const entries = parseEntries(text, values);
      store.importEntries(entries);
      report({ tone: "good", text: `Imported ${String(entries.length)} labels from ${file.name}.` });
    },
  ).catch((error: unknown) => {
    const reason = error instanceof Error ? error.message : String(error);
    report({ tone: "bad", text: `Could not import ${file.name}: ${reason}` });
  });
}

export function LabelWorkspace({ set }: { set: LabelSet }) {
  const store = useLabelStore(set.label_values);
  const [index, setIndex] = useState(0);
  const [message, setMessage] = useState<TransferMessage>(null);
  const item = set.items[index];
  const id = item?.trajectory.id ?? "";
  const move = (delta: number) => { setIndex((i) => Math.min(Math.max(i + delta, 0), set.items.length - 1)); };
  const label = (value: string) => { store.update(id, { label: value }); };
  useLabelKeys(set, move, label);
  if (item === undefined) return null;
  const count = toEntries(store.labels).length;
  return (
    <div className="label-layout">
      <TrajectoryPanel item={item} />
      <aside className="instrument label-panel" aria-label="Labelling controls">
        <Progress index={index} total={set.items.length} labelled={count} keys={Math.min(set.label_values.length, 9)} onMove={move} />
        {!store.persistent && <StorageNotice />}
        <LabelControls values={set.label_values} current={store.labels[id] ?? { label: "", note: "" }} onLabel={label} onNote={(note) => { store.update(id, { note }); }} />
        <Transfer count={count} message={message} onExport={() => { downloadText(serialise(store.labels), "labels.json"); setMessage({ tone: "good", text: `Exported ${String(count)} labels to labels.json.` }); }} onImport={(file) => { importFile(store, set.label_values, file, setMessage); }} />
      </aside>
    </div>
  );
}

function StorageNotice() {
  return (
    <StatePanel kind="notice" title="Browser storage is unavailable">
      <p>Labels are kept in memory until this page closes. Export them to keep them.</p>
    </StatePanel>
  );
}

function Progress({ index, total, labelled, keys, onMove }: { index: number; total: number; labelled: number; keys: number; onMove: (delta: number) => void }) {
  return (
    <div className="progress">
      <p className="progress__text" aria-live="polite">
        Trajectory {index + 1} of {total}. {labelled} labelled.
      </p>
      <div className="progress__nav">
        <button type="button" className="button" disabled={index === 0} onClick={() => { onMove(-1); }}>Previous</button>
        <button type="button" className="button" disabled={index >= total - 1} onClick={() => { onMove(1); }}>Next</button>
      </div>
      <p className="hint">
        Keys: <kbd>1</kbd> to <kbd>{keys}</kbd> label, <kbd>←</kbd> <kbd>→</kbd> or <kbd>p</kbd> <kbd>n</kbd> move
      </p>
    </div>
  );
}
