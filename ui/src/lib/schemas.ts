// Runtime checks for each file under data/. Types come from src/generated.
import type {
  AlignedRow,
  Evidence,
  EvidenceItem,
  ExperimentItem,
  FaultMark,
  GateReport,
  HeatCell,
  Interval,
  KPoint,
  LabelItem,
  LabelSet,
  MutantRow,
  NarrationStep,
  NotRun,
  OpenItems,
  ReliabilityReport,
  ReliabilitySeries,
  SafetyRow,
  Scenario,
  ScenarioIndexEntry,
  SiteMeta,
  StepView,
  StrategySummary,
  TrajectoryView,
  TrialOutcome,
} from "../generated/results";
import { arr, bool, int, InvalidDataError, nullable, num, obj, oneOf, optional, str, type Check } from "./validate";

const runStatus = oneOf(["measured", "not_run", "smoke"] as const);
const strategy = oneOf(["fixed-n", "sequential", "sequential-impact"] as const);
const decision = oneOf(["error", "inconclusive", "pass", "regression"] as const);

export const checkMeta: Check<SiteMeta> = obj<SiteMeta>({
  schema_version: int,
  data_commit: str,
  command: str,
  simulated_notice: optional(str),
});

const evidenceItem = obj<EvidenceItem>({
  id: str,
  label: str,
  value: str,
  detail: str,
  command: str,
  status: runStatus,
  simulated: bool,
});
export const checkEvidence: Check<Evidence> = obj<Evidence>({ items: arr(evidenceItem) });

const experimentItem = obj<ExperimentItem>({
  id: str,
  experiment: str,
  title: str,
  status: oneOf(["complete", "not_run", "partial"] as const),
  detail: str,
  command: str,
});
export const checkOpenItems: Check<OpenItems> = obj<OpenItems>({ items: arr(experimentItem), complete: int, total: int });

const outcome = obj<TrialOutcome>({
  verdict: oneOf(["diverged", "errored", "fail", "pass"] as const),
  checker_passed: bool,
  final_status: oneOf(["done", "failed", "missing", "unconfirmed"] as const),
  false_confirmation: optional(bool),
  duplicate_side_effect: optional(bool),
  policy_violation: optional(bool),
});
const faultMark = obj<FaultMark>({ operator: str, channel: str, target: str, params_text: str });
const stepView = obj<StepView>({
  index: int,
  kind: oneOf(["model_call", "notification", "other", "tool_call"] as const),
  key: str,
  title: str,
  request_text: str,
  response_text: str,
  status: oneOf(["error", "fault", "ok"] as const),
  faults: optional(arr(faultMark)),
});
const trajectory = obj<TrajectoryView>({
  id: str,
  label: str,
  subject: str,
  task: str,
  agent: str,
  model: str,
  simulated: bool,
  fault_plan: str,
  outcome,
  steps: arr(stepView),
  tokens: int,
});
const alignedRow = obj<AlignedRow>({
  op: oneOf(["base_only", "cand_only", "match"] as const),
  base: nullable(int),
  cand: nullable(int),
});
const narrationStep = obj<NarrationStep>({ row: int, text: str });

const scenarioShape = obj<Scenario>({
  id: str,
  title: str,
  question: str,
  mutant: nullable(str),
  baseline: trajectory,
  candidate: trajectory,
  alignment: arr(alignedRow),
  first_divergence: nullable(int),
  conclusion: str,
  narration: arr(narrationStep),
  simulated: bool,
  command: str,
});

function stepExists(steps: readonly StepView[], index: number | null, path: string): void {
  if (index !== null && !steps.some((s) => s.index === index)) {
    throw new InvalidDataError(path, "the index of a recorded step");
  }
}

/** Checks the shape, then that every index points at something that exists. */
export const checkScenario: Check<Scenario> = (value, path) => {
  const scenario = scenarioShape(value, path);
  const rows = scenario.alignment.length;
  scenario.alignment.forEach((row, i) => {
    stepExists(scenario.baseline.steps, row.base, `${path}.alignment[${String(i)}].base`);
    stepExists(scenario.candidate.steps, row.cand, `${path}.alignment[${String(i)}].cand`);
  });
  if (scenario.first_divergence !== null && scenario.first_divergence >= rows) {
    throw new InvalidDataError(`${path}.first_divergence`, "an index into alignment");
  }
  scenario.narration.forEach((step, i) => {
    if (step.row < 0 || step.row >= rows) throw new InvalidDataError(`${path}.narration[${String(i)}].row`, "an index into alignment");
  });
  return scenario;
};

export const checkScenarioIndex: Check<ScenarioIndexEntry[]> = arr(
  obj<ScenarioIndexEntry>({ id: str, title: str, file: str }),
);

const interval = obj<Interval>({ estimate: num, lo: num, hi: num });
const kPoint = obj<KPoint>({ k: int, interval, n_tasks: int, excluded_tasks: optional(arr(str)) });
const series = obj<ReliabilitySeries>({
  model: str,
  provider: str,
  simulated: bool,
  status: runStatus,
  fault_rate: num,
  trials_per_task: int,
  n_tasks: int,
  pass_hat_k: arr(kPoint),
  pass_at_k: arr(kPoint),
  command: str,
});

/** A cell that may say in how many of its trials the injected fault fired at least once. */
export interface FaultCell extends HeatCell {
  fired_trials?: number;
}
const heatCell = obj<FaultCell>({
  fault_class: str,
  model: str,
  simulated: bool,
  success: interval,
  retention: nullable(interval),
  n_trials: int,
  fired_trials: optional(int),
});
const safetyRow = obj<SafetyRow>({
  model: str,
  simulated: bool,
  fault_rate: num,
  n_trials: int,
  duplicate_side_effects: int,
  false_confirmations: int,
  policy_violations: int,
});
const notRun = obj<NotRun>({ experiment: str, reason: str, command: str, estimated_duration: str });
export const checkReliability: Check<ReliabilityReport> = obj<ReliabilityReport>({
  series: arr(series),
  heatmap: arr(heatCell),
  safety: arr(safetyRow),
  not_run: arr(notRun),
});

const mutantRow = obj<MutantRow>({
  id: str,
  kind: oneOf(["mutant", "null"] as const),
  subject: str,
  description: str,
  expected_failure: str,
  prediction: str,
  strategy,
  decision,
  trials: int,
  tokens: int,
  detected: bool,
  masked: bool,
  prediction_held: bool,
  tasks_replayed_clean: int,
  miss_decision: oneOf(["accept", "add-coverage", "fix-harness", "none", "pending"] as const),
  note: str,
  scenario: optional(nullable(str)),
});
const strategySummary = obj<StrategySummary>({
  strategy,
  mutants_detected: int,
  mutants_total: int,
  false_alarms: int,
  nulls_total: int,
  inconclusive: int,
  trials: int,
  tokens: int,
  median_tokens_per_decision: num,
  masked_changes: int,
});
export const checkGate: Check<GateReport> = obj<GateReport>({
  status: optional(runStatus),
  tier: int,
  simulated: bool,
  alpha: num,
  beta: num,
  min_effect: num,
  budget_trials: int,
  strategies: arr(strategySummary),
  rows: arr(mutantRow),
  command: str,
});

const labelItem = obj<LabelItem>({ trajectory, final_summary: str });
export const checkLabels: Check<LabelSet> = obj<LabelSet>({ items: arr(labelItem), label_values: arr(str) });
