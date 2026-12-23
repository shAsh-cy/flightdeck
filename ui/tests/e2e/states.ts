import { baseMeta, fixture, type Overrides } from "./fixtures";

export interface ViewState {
  view: string;
  state: string;
  hash: string;
  overrides?: Overrides;
  /** Selector that shows the state is rendered. */
  ready: string;
  /** Runs before navigation, for example to break localStorage. */
  init?: "no-storage";
  /** A model to pick in the reliability view. */
  model?: string;
  /** Show the loading screen, stopped this many milliseconds into its sequence. */
  loadingScreenAt?: number;
  /** The hero must be fully in the viewport at desktop sizes. */
  hero?: boolean;
}

function withoutKey(file: string, key: string): Overrides {
  const data = Object.fromEntries(Object.entries(fixture(file) as Record<string, unknown>).filter(([k]) => k !== key));
  return { [file]: { json: data } };
}

const reliability = fixture("reliability.json") as Record<string, unknown>;

export const STATES: ViewState[] = [
  { view: "shell", state: "loading-screen", hash: "#/", ready: ".check--ok", loadingScreenAt: 300 },
  { view: "shell", state: "loading-screen-failed", hash: "#/", ready: ".check--failed", loadingScreenAt: 450, overrides: { "evidence.json": { status: 500 } } },
  { view: "shell", state: "not-found", hash: "#/no/such/page", ready: ".lost" },
  { view: "diff", state: "divergence", hash: "#/", ready: ".row--divergence", hero: true },
  { view: "diff", state: "identical", hash: "#/diff/clean-replay", ready: ".hero", hero: true },
  { view: "diff", state: "stale", hash: "#/", ready: ".banner--warn", hero: true, overrides: { "meta.json": { json: { ...baseMeta(), schema_version: 2 } } } },
  { view: "diff", state: "loading", hash: "#/", ready: ".state--loading", overrides: { "scenarios/duplicate-refund.json": "pending" } },
  { view: "diff", state: "error", hash: "#/", ready: ".state--error", overrides: { "scenarios/index.json": { status: 500 } } },
  { view: "diff", state: "invalid", hash: "#/", ready: ".state--error", overrides: withoutKey("scenarios/duplicate-refund.json", "alignment") },
  { view: "diff", state: "empty", hash: "#/", ready: ".state--empty", overrides: { "scenarios/index.json": { json: [] } } },
  { view: "reliability", state: "simulated", hash: "#/reliability", ready: ".band-chart" },
  { view: "reliability", state: "not-run", hash: "#/reliability", ready: ".state--not-run", model: "qwen3.5-4b-q4_k_m" },
  { view: "reliability", state: "smoke", hash: "#/reliability", ready: ".state--notice", model: "llama-3.1-8b-instant" },
  { view: "reliability", state: "loading", hash: "#/reliability", ready: ".state--loading", overrides: { "reliability.json": "pending" } },
  { view: "reliability", state: "error", hash: "#/reliability", ready: ".state--error", overrides: { "reliability.json": { status: 404 } } },
  { view: "reliability", state: "invalid", hash: "#/reliability", ready: ".state--error", overrides: { "reliability.json": { json: { ...reliability, series: "none" } } } },
  { view: "reliability", state: "empty", hash: "#/reliability", ready: ".state--empty", overrides: { "reliability.json": { json: { ...reliability, series: [], heatmap: [], safety: [] } } } },
  { view: "gate", state: "results", hash: "#/gate", ready: ".table--changes" },
  { view: "gate", state: "not-run", hash: "#/gate", ready: ".state--not-run", overrides: { "gate.json": { json: { ...(fixture("gate.json") as Record<string, unknown>), status: "not_run", strategies: [], rows: [] } } } },
  { view: "gate", state: "loading", hash: "#/gate", ready: ".state--loading", overrides: { "gate.json": "pending" } },
  { view: "gate", state: "error", hash: "#/gate", ready: ".state--error", overrides: { "gate.json": { status: 500 } } },
  { view: "gate", state: "invalid", hash: "#/gate", ready: ".state--error", overrides: withoutKey("gate.json", "strategies") },
  { view: "label", state: "trajectory", hash: "#/label", ready: ".label-layout" },
  { view: "label", state: "no-storage", hash: "#/label", ready: ".label-panel .state--notice", init: "no-storage" },
  { view: "label", state: "empty", hash: "#/label", ready: ".state--empty", overrides: { "labels.json": { json: { items: [], label_values: ["pass", "fail"] } } } },
  { view: "label", state: "loading", hash: "#/label", ready: ".state--loading", overrides: { "labels.json": "pending" } },
  { view: "label", state: "error", hash: "#/label", ready: ".state--error", overrides: { "labels.json": { status: 500 } } },
];
