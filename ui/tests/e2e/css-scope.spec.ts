// All views share one style bundle, so a class of the diff view that another view also uses
// changes that view. This compares the sources and needs no page.
import { readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";

const SRC = resolve(import.meta.dirname, "../../src");
const read = (file: string): string => readFileSync(resolve(SRC, file), "utf8");
const FILES = readdirSync(SRC, { recursive: true, encoding: "utf8" }).map((file) => file.replaceAll("\\", "/"));
const DIFF_COMPONENTS = ["views/DiffView.tsx", "components/StepCard.tsx", "components/EvidenceStrip.tsx"];
/** Shown by the labelling view through the shared KindLabel, with the same look on purpose. */
const SHARED = ["kind"];

/** The first class of every selector: what the rest of the selector is scoped by. */
function rootClasses(css: string): string[] {
  const rules = css.replaceAll(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{}]+)\{/g);
  const selectors = [...rules].map((rule) => rule[1].trim()).filter((selector) => !selector.startsWith("@"));
  return selectors.flatMap((selector) => selector.split(",")).flatMap((part) => /\.([\w-]+)/.exec(part)?.[1] ?? []);
}

/** Every class name written in a component's className attributes. */
function classNames(source: string): string[] {
  const values = [...source.matchAll(/className=(?:"([^"]*)"|\{`([^`]*)`\})/g)].map((m) => m.slice(1).join(""));
  return values.flatMap((value) => value.replaceAll(/\$\{[^}]*\}/g, " ").split(/\s+/)).filter((name) => name !== "");
}

test("no other view uses a class that the diff view's styles start from", () => {
  const styles = FILES.filter((file) => file.startsWith("views/diff/") && file.endsWith(".css"));
  const roots = new Set(styles.map(read).flatMap(rootClasses));
  expect(roots).toContain("hero");
  const others = FILES.filter((file) => file.endsWith(".tsx") && !file.endsWith(".test.tsx") && !file.startsWith("views/diff/") && !DIFF_COMPONENTS.includes(file));
  expect(others.length).toBeGreaterThan(20);
  const leaks = others.flatMap((file) => classNames(read(file)).filter((name) => roots.has(name) && !SHARED.includes(name)).map((name) => `${file}: .${name}`));
  expect(leaks).toEqual([]);
});
