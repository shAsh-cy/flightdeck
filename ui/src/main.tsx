import "./design/fonts.css";
import "./design/tokens.css";
import "./design/base.css";
import "./design/components.css";
import "./design/table.css";
import "./shell/layout.css";
import "./shell/power-on.css";
import "./shell/not-found.css";
import "./shell/og.css";
import "./views/diff/diff.css";
import "./views/diff/step-card.css";
import "./views/diff/evidence.css";
import "./views/reliability/charts.css";
import "./views/gate/gate.css";
import "./views/label/label.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { applyTheme, DEFAULT_THEME, storedTheme } from "./lib/theme";

applyTheme(storedTheme() ?? DEFAULT_THEME);

const root = document.getElementById("root");
if (root === null) {
  throw new Error("missing #root element");
}
createRoot(root).render(
  <StrictMode>
    <App resultsCommit={__RESULTS_COMMIT__} />
  </StrictMode>,
);
