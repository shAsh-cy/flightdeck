import "./design/fonts.css";
import "./design/tokens.css";
import "./design/base.css";
import "./design/components.css";
import "./shell/layout.css";
import "./shell/not-found.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { applyTheme, DEFAULT_THEME, storedTheme } from "./lib/theme";
import { NotFound } from "./shell/NotFound";

applyTheme(storedTheme() ?? DEFAULT_THEME);

const root = document.getElementById("root");
if (root === null) {
  throw new Error("missing #root element");
}
createRoot(root).render(
  <StrictMode>
    <main className="lost-page">
      <NotFound path={window.location.pathname} home={import.meta.env.BASE_URL} />
    </main>
  </StrictMode>,
);
