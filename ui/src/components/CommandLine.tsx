import { useState } from "react";

type CopyState = "idle" | "copied" | "failed";

const MESSAGES: Record<CopyState, string> = {
  idle: "",
  copied: "Copied",
  failed: "Copy failed: select the command and copy it",
};

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

interface CommandLineProps {
  command: string;
  label?: string | undefined;
}

/** A command that reproduces a number, with a copy button. */
export function CommandLine({ command, label = "Command" }: CommandLineProps) {
  const [state, setState] = useState<CopyState>("idle");
  const copy = () => {
    void copyText(command).then((ok) => {
      setState(ok ? "copied" : "failed");
    });
  };
  return (
    <div className="command">
      <span className="command__label">{label}</span>
      <code className="command__text">{command}</code>
      <button type="button" className="button button--quiet command__copy" onClick={copy} aria-label={`Copy command: ${command}`}>
        Copy
      </button>
      <span className="command__status" role="status">
        {MESSAGES[state]}
      </span>
    </div>
  );
}
