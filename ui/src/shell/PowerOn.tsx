import { useCallback, useEffect, useState, type ReactNode } from "react";
import type { Evidence, SiteMeta } from "../generated/results";
import { Icon, type IconName } from "../components/Icon";
import { useCanvas } from "../design/useCanvas";
import { checkScenarioIndex } from "../lib/schemas";
import { useResource, type Resource } from "../lib/useResource";
import { bezelsFor, readPalette } from "./drawBezels";
import { FADE, mayOpen, preflight, rememberPowerOn, revealed, shouldPowerOn, useSequenceClock, type CheckState, type PreflightCheck } from "./preflight";

interface SiteData {
  meta: Resource<SiteMeta>;
  evidence: Resource<Evidence>;
}

const MARKS: Record<CheckState, { icon: IconName; word: string }> = {
  waiting: { icon: "clock", word: "Checking" },
  ok: { icon: "check", word: "OK" },
  failed: { icon: "cross", word: "Failed" },
};

function CheckRow({ check }: { check: PreflightCheck }) {
  const mark = MARKS[check.state];
  return (
    <li className={`check check--${check.state}`}>
      <span className="check__mark"><Icon name={mark.icon} label={mark.word} /></span>
      <span className="check__name">{check.name}</span>
      <span className="check__reading">{check.reading}</span>
    </li>
  );
}

function Verdict({ checks }: { checks: readonly PreflightCheck[] }) {
  const failed = checks.filter((check) => check.state === "failed").length;
  if (failed > 0) return <span className="power-on__verdict power-on__verdict--failed">{failed} of {checks.length} checks failed</span>;
  const cleared = checks.every((check) => check.state === "ok");
  return <span className={`plate power-on__verdict${cleared ? " power-on__verdict--cleared" : ""}`}>Cleared</span>;
}

/** Fills with the checks that answered. It starts a little filled: the page itself has loaded. */
function Progress({ checks }: { checks: readonly PreflightCheck[] }) {
  const done = checks.filter((check) => check.state !== "waiting").length;
  const share = (1 + done) / (1 + checks.length);
  return (
    <div className="power-on__progress">
      <div className="power-on__track" role="progressbar" aria-label="Checks" aria-valuemin={0} aria-valuemax={checks.length} aria-valuenow={done}>
        <span className="power-on__fill" style={{ transform: `scaleX(${String(share)})` }} />
      </div>
      <Verdict checks={checks} />
    </div>
  );
}

function Bezels() {
  const [draw] = useState(() => bezelsFor(() => readPalette(document.documentElement)));
  const canvas = useCanvas(draw);
  return <canvas ref={canvas} className="power-on__bezels" aria-hidden="true" />;
}

interface SequenceProps extends SiteData {
  onOpen: () => void;
}

function Sequence({ meta, evidence, onOpen }: SequenceProps) {
  const [scenarios] = useResource("data/scenarios/index.json", checkScenarioIndex);
  const elapsed = useSequenceClock();
  const checks = revealed(preflight({ meta, evidence, scenarios }), elapsed);
  const leaving = mayOpen(checks, elapsed);
  useEffect(() => {
    if (!leaving) return;
    rememberPowerOn();
    const timer = window.setTimeout(onOpen, FADE);
    return () => { window.clearTimeout(timer); };
  }, [leaving, onOpen]);
  return (
    <div className={`power-on${leaving ? " power-on--leaving" : ""}`} data-fps="loading">
      <div className="power-on__panel">
        <Bezels />
        <p className="plate power-on__title" role="status">Before start: loading Flightdeck</p>
        <ol className="power-on__checks">
          {checks.map((check) => <CheckRow key={check.name} check={check} />)}
        </ol>
        <Progress checks={checks} />
      </div>
    </div>
  );
}

/**
 * The power-on self-test, on the first visit of a session. Its words fade into the same
 * sky the site opens on, and the site mounts after that, so neither slows the other. A
 * failed check does not hold the site back: the view then shows the error in full.
 */
export function PowerOnGate({ meta, evidence, children }: SiteData & { children: ReactNode }) {
  const [open, setOpen] = useState(() => !shouldPowerOn());
  const onOpen = useCallback(() => { setOpen(true); }, []);
  return open ? children : <Sequence meta={meta} evidence={evidence} onOpen={onOpen} />;
}
