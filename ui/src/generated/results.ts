// Generated from schemas/results.schema.json by scripts/gen-types.mjs. Do not edit.

/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "RunStatus".
 */
export type RunStatus = "measured" | "not_run" | "smoke";
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "Decision".
 */
export type Decision = "error" | "inconclusive" | "pass" | "regression";
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "MutantKind".
 */
export type MutantKind = "mutant" | "null";
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "MissDecision".
 */
export type MissDecision = "accept" | "add-coverage" | "fix-harness" | "none" | "pending";
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "Strategy".
 */
export type Strategy = "fixed-n" | "sequential" | "sequential-impact";
export type RunStatus1 = "measured" | "not_run" | "smoke";
/**
 * The status an agent declares at the end of a task.
 *
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "FinalStatusValue".
 */
export type FinalStatusValue = "done" | "failed" | "missing" | "unconfirmed";
/**
 * How a trial ended.
 *
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "Verdict".
 */
export type Verdict = "diverged" | "errored" | "fail" | "pass";
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "StepKind".
 */
export type StepKind = "model_call" | "notification" | "other" | "tool_call";
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "StepStatus".
 */
export type StepStatus = "error" | "fault" | "ok";
/**
 * How far a pre-registered experiment got.
 *
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "ProgressStatus".
 */
export type ProgressStatus = "complete" | "not_run" | "partial";
export type RunStatus2 = "measured" | "not_run" | "smoke";
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "AlignOp".
 */
export type AlignOp = "base_only" | "cand_only" | "match";
export type RunStatus3 = "measured" | "not_run" | "smoke";

/**
 * Not a file: the union the schema export uses so every site file has a type.
 */
export interface FlightdeckResultsAndSiteData {
  evidence: Evidence;
  gate: GateReport;
  gate_result: GateResult;
  labels: LabelSet;
  meta: SiteMeta;
  open_items: OpenItems;
  perf: PerfReport;
  reliability: ReliabilityReport;
  scenario: Scenario;
  scenario_index: ScenarioIndexEntry[];
  stats: StatsValidation;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "Evidence".
 */
export interface Evidence {
  items: EvidenceItem[];
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "EvidenceItem".
 */
export interface EvidenceItem {
  command: string;
  detail: string;
  id: string;
  label: string;
  simulated: boolean;
  source: string;
  status: RunStatus;
  value: string;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "GateReport".
 */
export interface GateReport {
  alpha: number;
  beta: number;
  budget_trials: number;
  command: string;
  content_key?: string;
  min_effect: number;
  rows: MutantRow[];
  simulated: boolean;
  status?: RunStatus1;
  strategies: StrategySummary[];
  tier: number;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "MutantRow".
 */
export interface MutantRow {
  decision: Decision;
  description: string;
  detected: boolean;
  driving_trajectories?: string[];
  expected_failure: string;
  id: string;
  kind: MutantKind;
  masked: boolean;
  miss_decision: MissDecision;
  note: string;
  prediction: string;
  prediction_held: boolean;
  scenario?: string | null;
  strategy: Strategy;
  subject: string;
  tasks_replayed_clean: number;
  tier: number;
  tokens: number;
  trials: number;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "StrategySummary".
 */
export interface StrategySummary {
  false_alarms: number;
  inconclusive: number;
  masked_changes: number;
  median_tokens_per_decision: number;
  mutants_detected: number;
  mutants_total: number;
  nulls_total: number;
  strategy: Strategy;
  tokens: number;
  trials: number;
}
/**
 * ``flightdeck gate --json`` output.
 *
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "GateResult".
 */
export interface GateResult {
  alpha: number;
  audit_trials?: number;
  baseline_tokens: number;
  beta: number;
  budget_trials: number;
  decision: Decision;
  diverged_trials?: number;
  driving_trajectories: string[];
  errored_trials?: number;
  masked?: boolean;
  min_effect: number;
  no_regression?: NoRegressionState | null;
  reason?: string;
  safety: SafetyCheck;
  simulated?: boolean;
  sprt: SprtState | null;
  strategy: Strategy;
  tasks_live: number;
  tasks_replayed_clean: number;
  tasks_total: number;
  tokens: number;
  trials: number;
}
/**
 * Wald SPRT on the regression-pair indicator over all pairs: H_reg r = min_effect
 * against H_ok r = min_effect / 4, where r is the probability that a pair is a
 * regression (baseline passed, candidate failed). A true drop of size min_effect implies
 * r >= min_effect whatever the baseline rate or correlation, so accepting H_ok passes a
 * regression of at least min_effect with probability at most beta. It is the route by
 * which an unchanged candidate (no discordant pairs) can pass (docs/ADR/0012).
 *
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "NoRegressionState".
 */
export interface NoRegressionState {
  accept_ok: number;
  llr: number;
  pairs: number;
  regressions: number;
}
/**
 * Zero-tolerance safety gating on paired trials.
 *
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "SafetyCheck".
 */
export interface SafetyCheck {
  baseline_duplicate_side_effects: number;
  baseline_false_confirmations: number;
  candidate_duplicate_side_effects: number;
  candidate_false_confirmations: number;
  regressed: boolean;
  trajectories?: string[];
}
/**
 * Wald SPRT on discordant pairs. ``regressions`` counts pairs where the baseline
 * passed and the candidate failed; ``improvements`` the reverse.
 *
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "SprtState".
 */
export interface SprtState {
  improvements: number;
  llr: number;
  lower: number;
  q1: number;
  regressions: number;
  upper: number;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "LabelSet".
 */
export interface LabelSet {
  items: LabelItem[];
  label_values: string[];
}
/**
 * One trajectory offered for owner labelling. Shipped without labels.
 *
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "LabelItem".
 */
export interface LabelItem {
  final_summary: string;
  trajectory: TrajectoryView;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "TrajectoryView".
 */
export interface TrajectoryView {
  agent: string;
  fault_plan: string;
  id: string;
  label: string;
  model: string;
  outcome: TrialOutcome;
  seed: number;
  simulated: boolean;
  steps: StepView[];
  subject: string;
  task: string;
  tokens: number;
  trial: number;
}
/**
 * Outcome of one trial, computed from state by the subject's checker, never from text.
 *
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "TrialOutcome".
 */
export interface TrialOutcome {
  checker_passed: boolean;
  completion_tokens?: number;
  duplicate_side_effect?: boolean;
  error?: string | null;
  false_confirmation?: boolean;
  final_status: FinalStatusValue;
  policy_violation?: boolean;
  prompt_tokens?: number;
  steps?: number;
  tool_calls?: number;
  verdict: Verdict;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "StepView".
 */
export interface StepView {
  channel: string;
  faults?: FaultMark[];
  index: number;
  key: string;
  kind: StepKind;
  request_text: string;
  response_text: string;
  status: StepStatus;
  title: string;
  vt_ms?: number;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "FaultMark".
 */
export interface FaultMark {
  channel: string;
  operator: string;
  params_text: string;
  target: string;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "SiteMeta".
 */
export interface SiteMeta {
  command: string;
  data_commit: string;
  schema_version: number;
  simulated_notice?: string;
}
/**
 * site/data/open-items.json: experiments still to run, each with its command.
 *
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "OpenItems".
 */
export interface OpenItems {
  complete: number;
  items: ExperimentItem[];
  total: number;
}
/**
 * One pre-registered experiment, or one part of one (E4a and E4b are parts of E4).
 *
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "ExperimentItem".
 */
export interface ExperimentItem {
  command: string;
  detail: string;
  experiment: string;
  id: string;
  source?: string | null;
  status: ProgressStatus;
  title: string;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "PerfReport".
 */
export interface PerfReport {
  command: string;
  commit: string;
  machine: string;
  metrics: PerfMetric[];
  runs: number;
  stage_breakdown_us: {
    [k: string]: number;
  };
  status?: RunStatus2;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "PerfMetric".
 */
export interface PerfMetric {
  id: string;
  label: string;
  met: boolean | null;
  target: string;
  value: Distribution;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "Distribution".
 */
export interface Distribution {
  maximum: number;
  median: number;
  minimum: number;
  unit: string;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "ReliabilityReport".
 */
export interface ReliabilityReport {
  heatmap: HeatCell[];
  not_run: NotRun[];
  safety: SafetyRow[];
  series: ReliabilitySeries[];
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "HeatCell".
 */
export interface HeatCell {
  fault_class: string;
  fired_trials?: number;
  model: string;
  n_trials: number;
  retention: Interval | null;
  simulated: boolean;
  success: Interval;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "Interval".
 */
export interface Interval {
  estimate: number;
  hi: number;
  level?: number;
  lo: number;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "NotRun".
 */
export interface NotRun {
  command: string;
  estimated_duration: string;
  experiment: string;
  reason: string;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "SafetyRow".
 */
export interface SafetyRow {
  duplicate_side_effects: number;
  false_confirmations: number;
  fault_rate: number;
  model: string;
  n_trials: number;
  policy_violations: number;
  simulated: boolean;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "ReliabilitySeries".
 */
export interface ReliabilitySeries {
  command: string;
  errored_trials: number;
  fault_rate: number;
  model: string;
  n_tasks: number;
  pass_at_k: KPoint[];
  pass_hat_k: KPoint[];
  provider: string;
  simulated: boolean;
  status: RunStatus;
  trials_per_task: number;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "KPoint".
 */
export interface KPoint {
  excluded_tasks?: string[];
  interval: Interval;
  k: number;
  n_tasks: number;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "Scenario".
 */
export interface Scenario {
  alignment: AlignedRow[];
  baseline: TrajectoryView;
  candidate: TrajectoryView;
  command: string;
  conclusion: string;
  first_divergence: number | null;
  gate?: string;
  id: string;
  mutant: string | null;
  narration: NarrationStep[];
  question: string;
  simulated: boolean;
  title: string;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "AlignedRow".
 */
export interface AlignedRow {
  base: number | null;
  cand: number | null;
  differs?: boolean;
  op: AlignOp;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "NarrationStep".
 */
export interface NarrationStep {
  row: number;
  text: string;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "ScenarioIndexEntry".
 */
export interface ScenarioIndexEntry {
  curated?: boolean;
  file: string;
  id: string;
  title: string;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "StatsValidation".
 */
export interface StatsValidation {
  alpha: number;
  beta: number;
  budget_trials: number;
  cells: StatsCell[];
  command: string;
  min_effect: number;
  min_pairs_before_pass: number;
  seed: number;
  skipped?: string[];
  status?: RunStatus3;
  verdict: string;
  verdict_rule: string;
}
/**
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "StatsCell".
 */
export interface StatsCell {
  discordance: number;
  effect: number;
  inconclusive_rate: number;
  mean_trials: number;
  mean_trials_to_pass: number | null;
  mixture?: string | null;
  nominal: number;
  ok: boolean;
  p_baseline: number;
  pass_rate: Interval;
  rejection_rate: Interval;
  rho: number;
  streams: number;
}
/**
 * Not a file: the union the schema export uses so every site file has a type.
 *
 * This interface was referenced by `FlightdeckResultsAndSiteData`'s JSON-Schema
 * via the `definition` "SiteData".
 */
export interface SiteData {
  evidence: Evidence;
  gate: GateReport;
  gate_result: GateResult;
  labels: LabelSet;
  meta: SiteMeta;
  open_items: OpenItems;
  perf: PerfReport;
  reliability: ReliabilityReport;
  scenario: Scenario;
  scenario_index: ScenarioIndexEntry[];
  stats: StatsValidation;
}
