import { useEffect, useRef } from "react";
import type { NarrationStep } from "../../generated/results";
import { scrollToTop, scrollWithin } from "../../lib/scroll";

interface NarrationProps {
  steps: readonly NarrationStep[];
  current: number;
  onGo: (step: number) => void;
}

/** The story of the two runs, one line per event. The current line is always in view. */
export function Narration({ steps, current, onGo }: NarrationProps) {
  const list = useRef<HTMLOListElement>(null);
  useEffect(() => {
    scrollWithin(list.current, '[aria-current="step"]', scrollToTop);
  }, [current]);
  return (
    <aside className="narration" aria-labelledby="narration-title">
      <div className="narration__head">
        <h2 id="narration-title" className="narration__title">Walkthrough</h2>
        {steps.length > 0 && <span className="narration__count" aria-live="polite">Step {current + 1} of {steps.length}</span>}
      </div>
      {steps.length === 0 && <p className="muted">This scenario has no walkthrough.</p>}
      <ol className="narration__list" ref={list}>
        {steps.map((step, i) => (
          <li key={`${String(step.row)}-${String(i)}`}>
            <button type="button" className="narration__step" aria-current={i === current ? "step" : undefined} onClick={() => { onGo(i); }}>
              {step.text}
            </button>
          </li>
        ))}
      </ol>
      {steps.length > 1 && <p className="hint narration__keys">Keys: <kbd>p</kbd> back, <kbd>n</kbd> on, or <kbd>←</kbd> <kbd>→</kbd></p>}
    </aside>
  );
}
