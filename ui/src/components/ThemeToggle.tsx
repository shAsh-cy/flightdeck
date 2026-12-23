import { useState } from "react";
import { currentTheme, saveTheme, type Theme } from "../lib/theme";
import { Icon } from "./Icon";

/** The Night and Day switch. On means night. */
export function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>(currentTheme);
  const [moved, setMoved] = useState(false);
  const night = theme === "dark";
  const toggle = () => {
    const next: Theme = night ? "light" : "dark";
    saveTheme(next);
    setTheme(next);
    setMoved(true);
  };
  return (
    <button type="button" role="switch" className="theme-switch" aria-checked={night} aria-label="Night theme" data-moved={moved ? "" : undefined} onClick={toggle}>
      <span className="plate theme-switch__state" aria-hidden="true">{night ? "Night" : "Day"}</span>
      <span className="theme-switch__track" aria-hidden="true">
        <span className="theme-switch__knob"><Icon name={night ? "moon" : "sun"} /></span>
      </span>
    </button>
  );
}
