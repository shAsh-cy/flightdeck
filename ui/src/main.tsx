import "@fontsource/inter/latin-400.css";
import "@fontsource/inter/latin-600.css";
import "@fontsource/ibm-plex-mono/latin-400.css";
import "./design/tokens.css";
import "./design/base.css";
import "./design/components.css";
import "./design/table.css";
import "./shell/layout.css";
import "./views/diff/diff.css";
import "./views/diff/step-card.css";
import "./views/diff/evidence.css";
import "./views/reliability/charts.css";
import "./views/gate/gate.css";
import "./views/label/label.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { applyTheme, storedTheme } from "./lib/theme";

applyTheme(storedTheme());

const root = document.getElementById("root");
if (root === null) {
  throw new Error("missing #root element");
}
createRoot(root).render(
  <StrictMode>
    <App resultsCommit={__RESULTS_COMMIT__} />
  </StrictMode>,
);
