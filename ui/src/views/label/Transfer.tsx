import type { ChangeEvent } from "react";

export type TransferMessage = { tone: "good" | "bad"; text: string } | null;

interface TransferProps {
  count: number;
  onExport: () => void;
  onImport: (file: File) => void;
  message: TransferMessage;
}

export function Transfer({ count, onExport, onImport, message }: TransferProps) {
  const pick = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (file !== undefined) onImport(file);
    event.target.value = "";
  };
  return (
    <div className="transfer">
      <h3 className="panel__title">Export and import</h3>
      <p className="muted">Exports a JSON list of trajectory_id, label and note. {count} labelled.</p>
      <div className="transfer__buttons">
        <button type="button" className="button" onClick={onExport} disabled={count === 0}>
          Export labels
        </button>
        <label className="button file-button">
          Import labels
          <input type="file" accept="application/json,.json" className="sr-only" onChange={pick} />
        </label>
      </div>
      <p className={`transfer__message${message === null ? "" : ` transfer__message--${message.tone}`}`} role="status">
        {message?.text}
      </p>
    </div>
  );
}
