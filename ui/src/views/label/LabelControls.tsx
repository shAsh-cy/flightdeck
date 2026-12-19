import type { ChangeEvent } from "react";
import type { LabelValue } from "../../lib/labels";

interface LabelControlsProps {
  values: readonly string[];
  current: LabelValue;
  onLabel: (label: string) => void;
  onNote: (note: string) => void;
}

export function LabelControls({ values, current, onLabel, onNote }: LabelControlsProps) {
  return (
    <fieldset className="label-controls">
      <legend className="panel__title">Label</legend>
      <div className="label-buttons">
        {values.map((value, i) => (
          <button
            key={value}
            type="button"
            className={`button label-button${current.label === value ? " button--primary" : ""}`}
            aria-pressed={current.label === value}
            aria-keyshortcuts={i < 9 ? String(i + 1) : undefined}
            onClick={() => { onLabel(current.label === value ? "" : value); }}
          >
            {i < 9 && <kbd>{i + 1}</kbd>} {value}
          </button>
        ))}
      </div>
      <label className="field">
        <span className="field__label">Note (optional)</span>
        <textarea rows={3} value={current.note} onChange={(e: ChangeEvent<HTMLTextAreaElement>) => { onNote(e.target.value); }} />
      </label>
    </fieldset>
  );
}
