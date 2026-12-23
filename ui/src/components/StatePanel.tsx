import type { ReactNode } from "react";
import { Dial, type DialReading } from "../design/Dial";
import type { LoadError } from "../lib/load";
import { CommandLine } from "./CommandLine";

type PanelKind = "loading" | "empty" | "error" | "not-run" | "notice";

const READINGS: Record<PanelKind, DialReading> = {
  loading: "sweeping",
  empty: "empty",
  error: "crossed",
  "not-run": "flagged",
  notice: "caution",
};

interface StatePanelProps {
  kind: PanelKind;
  title: string;
  children?: ReactNode;
  command?: string | undefined;
  commandLabel?: string | undefined;
  action?: ReactNode;
}

/** One designed state of a view, drawn as an instrument: loading, empty, error, not run, or a notice. */
export function StatePanel({ kind, title, children, command, commandLabel, action }: StatePanelProps) {
  const role = kind === "error" ? "alert" : kind === "loading" ? "status" : undefined;
  return (
    <div className={`state state--${kind}`} role={role}>
      <Dial reading={READINGS[kind]} />
      <div className="state__body">
        <p className="state__title">{title}</p>
        {children !== undefined && <div className="state__detail">{children}</div>}
        {command !== undefined && <CommandLine command={command} label={commandLabel} />}
        {action}
      </div>
    </div>
  );
}

export function LoadingPanel({ what }: { what: string }) {
  return (
    <StatePanel kind="loading" title={`Loading ${what}`}>
      <div className="skeleton" aria-hidden="true">
        <span className="skeleton__bar" />
        <span className="skeleton__bar skeleton__bar--short" />
        <span className="skeleton__bar" />
      </div>
    </StatePanel>
  );
}

interface ErrorPanelProps {
  what: string;
  error: LoadError;
  retry: () => void;
  regenerate: string;
}

export function ErrorPanel({ what, error, retry, regenerate }: ErrorPanelProps) {
  const fetchFailed = error.kind === "fetch";
  return (
    <StatePanel
      kind="error"
      title={fetchFailed ? `Could not load ${what}` : `The file behind ${what} is not valid`}
      command={regenerate}
      commandLabel="Regenerate"
      action={
        <button type="button" className="button" onClick={retry}>
          {fetchFailed ? "Try again" : "Load again after regenerating"}
        </button>
      }
    >
      <p>
        <code>{error.url}</code>: {error.message}.
      </p>
    </StatePanel>
  );
}
