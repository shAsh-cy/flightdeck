import type { NarrationStep } from "../../generated/results";

interface NarrationProps {
  steps: readonly NarrationStep[];
  current: number;
  onGo: (step: number) => void;
}

export function Narration({ steps, current, onGo }: NarrationProps) {
  if (steps.length === 0) {
    return (
      <aside className="narration" aria-labelledby="narration-title">
        <h2 id="narration-title" className="narration__title">Walkthrough</h2>
        <p className="muted">This scenario has no walkthrough.</p>
      </aside>
    );
  }
  return (
    <aside className="narration" aria-labelledby="narration-title">
      <div className="narration__head">
        <h2 id="narration-title" className="narration__title">Walkthrough</h2>
        <span className="narration__count" aria-live="polite">
          Step {current + 1} of {steps.length}
        </span>
      </div>
      <ol className="narration__list">
        {steps.map((step, i) => (
          <li key={`${String(step.row)}-${String(i)}`}>
            <button type="button" className="narration__step" aria-current={i === current ? "step" : undefined} onClick={() => { onGo(i); }}>
              {step.text}
            </button>
          </li>
        ))}
      </ol>
      <NarrationNav count={steps.length} current={current} onGo={onGo} />
    </aside>
  );
}

function NarrationNav({ count, current, onGo }: { count: number; current: number; onGo: (step: number) => void }) {
  return (
    <div className="narration__nav">
      <button type="button" className="button" disabled={current === 0} onClick={() => { onGo(current - 1); }}>
        Previous
      </button>
      <button type="button" className="button button--primary" disabled={current >= count - 1} onClick={() => { onGo(current + 1); }}>
        Next
      </button>
      <p className="hint">
        Keys: <kbd>←</kbd> <kbd>→</kbd> or <kbd>p</kbd> <kbd>n</kbd>
      </p>
    </div>
  );
}
