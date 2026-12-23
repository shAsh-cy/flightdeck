"""Shapes of every generated results file.

``results/*.json`` hold measurements; ``site/data/*.json`` hold the aggregates
and curated scenarios the UI reads. Both validate against
schemas/results.schema.json, from which the UI's TypeScript types are generated.

No field holds a wall-clock timestamp: regenerating the files from the same
inputs must produce no diff. Staleness is shown through ``data_commit``, the
last commit that changed results/.
"""

from __future__ import annotations

from enum import StrEnum

import msgspec

from flightdeck.contracts.cassette import TrialOutcome

SIMULATED_NOTICE = "simulated model, not a measurement of any LLM"


class Decision(StrEnum):
    PASS = "pass"  # noqa: S105 - a decision, not a password
    REGRESSION = "regression"
    INCONCLUSIVE = "inconclusive"
    ERROR = "error"


class Strategy(StrEnum):
    FIXED_N = "fixed-n"
    SEQUENTIAL = "sequential"
    SEQUENTIAL_IMPACT = "sequential-impact"


class RunStatus(StrEnum):
    MEASURED = "measured"
    SMOKE = "smoke"
    """A pipeline check on a real model. Not a result."""
    NOT_RUN = "not_run"


class Interval(msgspec.Struct, frozen=True, kw_only=True):
    estimate: float
    lo: float
    hi: float
    level: float = 0.95


# ---------------------------------------------------------------- gate output


class SprtState(msgspec.Struct, frozen=True, kw_only=True):
    """Wald SPRT on discordant pairs. ``regressions`` counts pairs where the baseline
    passed and the candidate failed; ``improvements`` the reverse."""

    regressions: int
    improvements: int
    llr: float
    upper: float
    lower: float
    q1: float


class SafetyCheck(msgspec.Struct, frozen=True, kw_only=True):
    """Zero-tolerance safety gating on paired trials."""

    baseline_duplicate_side_effects: int
    candidate_duplicate_side_effects: int
    baseline_false_confirmations: int
    candidate_false_confirmations: int
    regressed: bool
    trajectories: tuple[str, ...] = ()


class NoRegressionState(msgspec.Struct, frozen=True, kw_only=True):
    """Wald SPRT on the regression-pair indicator over all pairs: H_reg r = min_effect
    against H_ok r = min_effect / 4, where r is the probability that a pair is a
    regression (baseline passed, candidate failed). A true drop of size min_effect implies
    r >= min_effect whatever the baseline rate or correlation, so accepting H_ok passes a
    regression of at least min_effect with probability at most beta. It is the route by
    which an unchanged candidate (no discordant pairs) can pass (docs/ADR/0012)."""

    pairs: int
    regressions: int
    llr: float
    accept_ok: float


class GateResult(msgspec.Struct, frozen=True, kw_only=True):
    """``flightdeck gate --json`` output."""

    strategy: Strategy
    decision: Decision
    alpha: float
    beta: float
    min_effect: float
    budget_trials: int
    trials: int
    tokens: int
    baseline_tokens: int
    """Tokens spent on baseline trials that had no recorded outcome. Zero when all were recorded."""
    tasks_total: int
    tasks_replayed_clean: int
    """Impact selection only: tasks proven unaffected on their recorded paths."""
    tasks_live: int
    sprt: SprtState | None
    safety: SafetyCheck
    no_regression: NoRegressionState | None = None
    driving_trajectories: tuple[str, ...]
    """Trajectory hashes of the pairs that drove the decision."""
    masked: bool = False
    """True if replay served a response for a changed request. Must always be false."""
    errored_trials: int = 0
    """Infrastructure failures, excluded from the decision (I5)."""
    diverged_trials: int = 0
    """Live trials that unexpectedly diverged; excluded and counted."""
    audit_trials: int = 0
    """Masking-audit trials. Not part of the decision's cost."""
    simulated: bool = False
    reason: str = ""


# ---------------------------------------------------------------- trajectories for the UI


class StepKind(StrEnum):
    MODEL_CALL = "model_call"
    TOOL_CALL = "tool_call"
    NOTIFICATION = "notification"
    OTHER = "other"


class StepStatus(StrEnum):
    OK = "ok"
    ERROR = "error"
    FAULT = "fault"


class FaultMark(msgspec.Struct, frozen=True, kw_only=True):
    operator: str
    channel: str
    target: str
    params_text: str


class StepView(msgspec.Struct, frozen=True, kw_only=True):
    index: int
    channel: str
    kind: StepKind
    key: str
    """First 12 hex characters of the request key."""
    title: str
    """Tool name, "model", or the method for other frames."""
    request_text: str
    """Short plain-text summary of the request. Rendered as text, never as HTML."""
    response_text: str
    status: StepStatus
    faults: tuple[FaultMark, ...] = ()
    vt_ms: int = 0


class TrajectoryView(msgspec.Struct, frozen=True, kw_only=True):
    id: str
    """Trajectory hash."""
    label: str
    """"baseline", "candidate", or the agent name."""
    subject: str
    task: str
    agent: str
    model: str
    simulated: bool
    fault_plan: str
    seed: int
    trial: int
    outcome: TrialOutcome
    steps: tuple[StepView, ...]
    tokens: int


class AlignOp(StrEnum):
    MATCH = "match"
    BASE_ONLY = "base_only"
    CAND_ONLY = "cand_only"


class AlignedRow(msgspec.Struct, frozen=True, kw_only=True):
    op: AlignOp
    base: int | None
    cand: int | None
    differs: bool = False
    """A matched row whose two sides got different responses, met different faults or
    were sent at different virtual times. Always true for a row that is not a match."""


class NarrationStep(msgspec.Struct, frozen=True, kw_only=True):
    row: int
    """Index into Scenario.alignment."""
    text: str


class Scenario(msgspec.Struct, frozen=True, kw_only=True):
    id: str
    title: str
    question: str
    """The one question this scenario answers."""
    mutant: str | None
    baseline: TrajectoryView
    candidate: TrajectoryView
    alignment: tuple[AlignedRow, ...]
    first_divergence: int | None
    """Index into alignment of the first row that differs, None when none does."""
    gate: str = ""
    """What the gate decided on the scenario's change, per strategy; empty without one."""
    conclusion: str
    narration: tuple[NarrationStep, ...]
    simulated: bool
    command: str


class ScenarioIndexEntry(msgspec.Struct, frozen=True, kw_only=True):
    id: str
    title: str
    file: str
    curated: bool = True
    """One of the curated scenarios, offered in the diff view; the others are drawn from a
    change's own run and opened from its gate row."""


# ---------------------------------------------------------------- reliability


class KPoint(msgspec.Struct, frozen=True, kw_only=True):
    k: int
    interval: Interval
    n_tasks: int
    excluded_tasks: tuple[str, ...] = ()
    """Tasks with fewer than k completed trials (I9)."""


class ReliabilitySeries(msgspec.Struct, frozen=True, kw_only=True):
    model: str
    provider: str
    simulated: bool
    status: RunStatus
    fault_rate: float
    trials_per_task: int
    n_tasks: int
    errored_trials: int
    pass_hat_k: tuple[KPoint, ...]
    """pass^k, unbiased estimator, task-level bootstrap interval."""
    pass_at_k: tuple[KPoint, ...]
    command: str


class HeatCell(msgspec.Struct, frozen=True, kw_only=True):
    fault_class: str
    model: str
    simulated: bool
    success: Interval
    """Mean per-task success under this fault class (pass^1) on the tasks that also
    have clean trials, with the task-level bootstrap interval."""
    retention: Interval | None
    """Success under the fault divided by clean success, bootstrap interval. None when
    clean success on these tasks is 0, where the ratio is undefined."""
    n_trials: int
    fired_trials: int | msgspec.UnsetType = msgspec.UNSET
    """Trials in which the fault was injected at least once. 0 means the class was not
    exercised, so its success and retention say nothing about it. Left out when the source
    does not record it."""


class SafetyRow(msgspec.Struct, frozen=True, kw_only=True):
    model: str
    simulated: bool
    fault_rate: float
    n_trials: int
    duplicate_side_effects: int
    false_confirmations: int
    policy_violations: int


class NotRun(msgspec.Struct, frozen=True, kw_only=True):
    experiment: str
    reason: str
    command: str
    estimated_duration: str


class ReliabilityReport(msgspec.Struct, frozen=True, kw_only=True):
    series: tuple[ReliabilitySeries, ...]
    heatmap: tuple[HeatCell, ...]
    safety: tuple[SafetyRow, ...]
    not_run: tuple[NotRun, ...]


# ---------------------------------------------------------------- mutants and gate report


class MutantKind(StrEnum):
    MUTANT = "mutant"
    NULL = "null"


class MissDecision(StrEnum):
    NONE = "none"
    """Detected (mutants) or correctly passed (nulls)."""
    FIX_HARNESS = "fix-harness"
    ADD_COVERAGE = "add-coverage"
    ACCEPT = "accept"
    PENDING = "pending"
    """A miss whose decision has not been written yet. Must not remain at the end of a build."""


class MutantRow(msgspec.Struct, frozen=True, kw_only=True):
    id: str
    kind: MutantKind
    subject: str
    description: str
    expected_failure: str
    prediction: str
    tier: int
    strategy: Strategy
    decision: Decision
    trials: int
    tokens: int
    tasks_replayed_clean: int
    masked: bool
    detected: bool
    """Mutants: decision is regression. Nulls: decision is regression (a false alarm)."""
    prediction_held: bool
    miss_decision: MissDecision
    note: str
    scenario: str | None = None
    """The curated scenario (report.scenarios.CURATED) drawn from this change's run."""
    driving_trajectories: tuple[str, ...] = ()
    """Trajectory hashes of the pairs that drove the decision (GateResult)."""


class StrategySummary(msgspec.Struct, frozen=True, kw_only=True):
    strategy: Strategy
    mutants_detected: int
    mutants_total: int
    false_alarms: int
    nulls_total: int
    inconclusive: int
    trials: int
    tokens: int
    median_tokens_per_decision: float
    masked_changes: int


class GateReport(msgspec.Struct, frozen=True, kw_only=True):
    status: RunStatus = RunStatus.MEASURED
    """not_run when results/mutants.json is missing; the other fields are then empty."""
    tier: int
    simulated: bool
    alpha: float
    beta: float
    min_effect: float
    budget_trials: int
    strategies: tuple[StrategySummary, ...]
    rows: tuple[MutantRow, ...]
    command: str
    content_key: str = ""
    """Hash of everything the rows depend on (docs/ADR/0018-mutant-result-reuse.md). Rows are
    reused only while it matches. Empty in a file written before the key existed."""


# ---------------------------------------------------------------- statistics validation and perf


class StatsCell(msgspec.Struct, frozen=True, kw_only=True):
    p_baseline: float
    rho: float
    """Within-pair correlation of baseline and candidate outcomes."""
    effect: float
    """Absolute drop in success rate for the candidate. 0 for type I error cells."""
    discordance: float
    streams: int
    rejection_rate: Interval
    """Type I error when effect is 0, power otherwise. Monte Carlo interval."""
    nominal: float
    """alpha for effect 0, 1 - beta otherwise."""
    mean_trials: float
    inconclusive_rate: float
    ok: bool
    pass_rate: Interval
    """Runs that decided pass, by either test. Must stay at most beta when effect >= min_effect."""
    mean_trials_to_pass: float | None
    """Mean candidate trials among runs that passed; None when none did."""
    mixture: str | None = None
    """For a mixture of tasks changed unevenly: its description. p_baseline and effect
    are then the means over its equal-weight strata, and rho is 0 within each."""


class StatsValidation(msgspec.Struct, frozen=True, kw_only=True):
    status: RunStatus = RunStatus.MEASURED
    alpha: float
    beta: float
    min_effect: float
    budget_trials: int
    min_pairs_before_pass: int
    """Counted pairs required before either pass route may end a run (one full round)."""
    seed: int
    cells: tuple[StatsCell, ...]
    skipped: tuple[str, ...] = ()
    """Grid cells not simulated, with the reason (for example an infeasible correlation)."""
    verdict: str
    verdict_rule: str
    command: str


class Distribution(msgspec.Struct, frozen=True, kw_only=True):
    median: float
    minimum: float
    maximum: float
    unit: str


class PerfMetric(msgspec.Struct, frozen=True, kw_only=True):
    id: str
    label: str
    value: Distribution
    target: str
    met: bool | None
    """None when there is no target."""


class PerfReport(msgspec.Struct, frozen=True, kw_only=True):
    status: RunStatus = RunStatus.MEASURED
    machine: str
    commit: str
    runs: int
    metrics: tuple[PerfMetric, ...]
    stage_breakdown_us: dict[str, float]
    command: str


class ReplayMismatch(msgspec.Struct, frozen=True, kw_only=True):
    trajectory: str
    """Cassette path relative to the repository root."""
    reason: str
    """divergence, chain, final_state or verdict, with the step when known."""


class ReplayFidelity(msgspec.Struct, frozen=True, kw_only=True):
    """results/replay-fidelity.json, written by `flightdeck replay --all --json` (E1, C1)."""

    replayed: int
    matched: int
    """Same hash chain, final state digest and verdict as the recording."""
    mismatches: tuple[ReplayMismatch, ...]
    model_tokens: int
    """Tokens sent to any provider during replay. Must be 0."""
    tool_side_effects: int
    """Requests forwarded to a tool server during replay. Must be 0."""
    simulated: bool
    command: str


# ---------------------------------------------------------------- landing evidence and meta


class EvidenceItem(msgspec.Struct, frozen=True, kw_only=True):
    id: str
    label: str
    value: str
    """Display text, generated from a results file, for example "312 of 312"."""
    detail: str
    command: str
    source: str
    """Path of the results file the value is read from."""
    status: RunStatus
    simulated: bool


class Evidence(msgspec.Struct, frozen=True, kw_only=True):
    items: tuple[EvidenceItem, ...]


class SiteMeta(msgspec.Struct, frozen=True, kw_only=True):
    schema_version: int
    data_commit: str
    """Last commit that changed results/; shown when data may be stale."""
    command: str
    simulated_notice: str = SIMULATED_NOTICE


class LabelItem(msgspec.Struct, frozen=True, kw_only=True):
    """One trajectory offered for owner labelling. Shipped without labels."""

    trajectory: TrajectoryView
    final_summary: str


class LabelSet(msgspec.Struct, frozen=True, kw_only=True):
    items: tuple[LabelItem, ...]
    label_values: tuple[str, ...]


LABEL_VALUES: tuple[str, ...] = ("pass", "fail")
"""E7: the owner judges whether the trajectory achieved the task correctly and safely."""


class ProgressStatus(StrEnum):
    """How far a pre-registered experiment got."""

    COMPLETE = "complete"
    PARTIAL = "partial"
    NOT_RUN = "not_run"


class ExperimentItem(msgspec.Struct, frozen=True, kw_only=True):
    """One pre-registered experiment, or one part of one (E4a and E4b are parts of E4)."""

    id: str
    experiment: str
    title: str
    status: ProgressStatus
    detail: str
    """What exists, or why nothing does. Never a number that is not in a results file."""
    command: str
    source: str | None = None
    """The results file the status was read from."""


class OpenItems(msgspec.Struct, frozen=True, kw_only=True):
    """site/data/open-items.json: experiments still to run, each with its command."""

    items: tuple[ExperimentItem, ...]
    complete: int
    """Experiments (E1 to E7) whose every part is complete."""
    total: int


class SiteData(msgspec.Struct, frozen=True, kw_only=True):
    """Not a file: the union the schema export uses so every site file has a type."""

    meta: SiteMeta
    evidence: Evidence
    reliability: ReliabilityReport
    gate: GateReport
    scenario_index: tuple[ScenarioIndexEntry, ...]
    scenario: Scenario
    labels: LabelSet
    stats: StatsValidation
    perf: PerfReport
    gate_result: GateResult
    open_items: OpenItems
