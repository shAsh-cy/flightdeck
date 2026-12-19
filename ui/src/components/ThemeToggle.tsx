import { useState } from "react";
import { saveTheme, storedTheme, useSystemTheme, type Theme } from "../lib/theme";
import { Icon } from "./Icon";

/** Switches between light and dark. Until used, the page follows the system setting. */
export function ThemeToggle() {
  const system = useSystemTheme();
  const [choice, setChoice] = useState<Theme | null>(storedTheme);
  const effective = choice ?? system;
  const next: Theme = effective === "dark" ? "light" : "dark";
  const toggle = () => {
    saveTheme(next);
    setChoice(next);
  };
  return (
    <button type="button" className="button button--quiet theme-toggle" onClick={toggle} aria-label={`Switch to ${next} theme`}>
      <Icon name={next === "dark" ? "moon" : "sun"} />
      <span className="theme-toggle__text">{next === "dark" ? "Dark" : "Light"} theme</span>
    </button>
  );
}
