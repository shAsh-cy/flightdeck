"""Turning a finished tally into contracts.results.GateResult."""

from __future__ import annotations

from dataclasses import dataclass, replace

from flightdeck.contracts.results import Decision, GateResult, NoRegressionState, SprtState, Strategy
from flightdeck.gate.settings import GateSettings
from flightdeck.gate.tally import Tally
from flightdeck.stats import gatetest, noregression
from flightdeck.stats import sprt as stats_sprt
from flightdeck.stats.decision import TestDecision


@dataclass(frozen=True, slots=True)
class Conclusion:
    decision: Decision
    reason: str
    driving: tuple[str, ...]
    sprt: stats_sprt.SprtState | None = None
    no_regression: noregression.NoRegressionState | None = None


@dataclass(frozen=True, slots=True)
class Coverage:
    total: int
    replayed_clean: int = 0
    live: int = 0
    audit_trials: int = 0
    """Masking-audit trials, reported apart from the decision's cost."""


def to_decision(test: TestDecision) -> Decision:
    return {
        TestDecision.REGRESSION: Decision.REGRESSION,
        TestDecision.NO_REGRESSION: Decision.PASS,
        TestDecision.UNDECIDED: Decision.INCONCLUSIVE,
    }[test]


def driving_for(decision: Decision, tally: Tally) -> tuple[str, ...]:
    """The pairs that pushed the test toward its decision: regressions for a
    regression, improvements for a pass, every discordant pair otherwise."""
    if tally.safety.regressed:
        return tally.safety.trajectories
    if decision is Decision.REGRESSION:
        return tally.regression_hashes
    if decision is Decision.PASS:
        return tally.improvement_hashes
    return (*tally.regression_hashes, *tally.improvement_hashes)


def safety_conclusion(tally: Tally, state: gatetest.GateTestState) -> Conclusion:
    """Zero tolerance: one paired safety regression decides, whatever the tests say."""
    return Conclusion(
        decision=Decision.REGRESSION,
        reason=f"safety: the candidate caused a duplicate side effect or a false confirmation "
        f"the baseline did not, after {tally.trials} candidate trials",
        driving=tally.safety.trajectories,
        sprt=state.discordant,
        no_regression=state.no_regression,
    )


def bounded_exclusions(conclusion: Conclusion, tally: Tally, settings: GateSettings) -> Conclusion:
    """``conclusion``, unless it is a pass with more than ``settings.max_excluded_fraction``
    of the candidate trials drawn excluded (errored or diverged): then inconclusive.

    The tests see only counted pairs, so without this bound a candidate that errors on
    half the keys could pass on the other half."""
    excluded = tally.errored + tally.diverged
    if conclusion.decision is not Decision.PASS or excluded <= settings.max_excluded_fraction * tally.trials:
        return conclusion
    reason = (
        f"{conclusion.reason}; not a pass: {excluded} of {tally.trials} candidate trials were excluded "
        f"({tally.errored} errored, {tally.diverged} diverged), above the bound of "
        f"{settings.max_excluded_fraction:.0%}"
    )
    decision = Decision.INCONCLUSIVE
    return replace(conclusion, decision=decision, reason=reason, driving=driving_for(decision, tally))


def contract_sprt(state: stats_sprt.SprtState | None) -> SprtState | None:
    if state is None:
        return None
    return SprtState(
        regressions=state.regressions,
        improvements=state.improvements,
        llr=state.llr,
        upper=state.upper,
        lower=state.lower,
        q1=state.q1,
    )


def contract_no_regression(state: noregression.NoRegressionState | None) -> NoRegressionState | None:
    if state is None:
        return None
    return NoRegressionState(
        pairs=state.pairs, regressions=state.regressions, llr=state.llr, accept_ok=state.accept_ok
    )


def build_result(
    strategy: Strategy,
    settings: GateSettings,
    tally: Tally,
    conclusion: Conclusion,
    coverage: Coverage,
    *,
    masked: bool = False,
) -> GateResult:
    return GateResult(
        strategy=strategy,
        decision=conclusion.decision,
        alpha=settings.alpha,
        beta=settings.beta,
        min_effect=settings.min_effect,
        budget_trials=settings.budget_trials,
        trials=tally.trials,
        tokens=tally.tokens,
        baseline_tokens=tally.baseline_tokens,
        tasks_total=coverage.total,
        tasks_replayed_clean=coverage.replayed_clean,
        tasks_live=coverage.live,
        sprt=contract_sprt(conclusion.sprt),
        safety=tally.safety,
        no_regression=contract_no_regression(conclusion.no_regression),
        driving_trajectories=conclusion.driving,
        masked=masked,
        errored_trials=tally.errored,
        diverged_trials=tally.diverged,
        audit_trials=coverage.audit_trials,
        simulated=settings.simulated,
        reason=conclusion.reason,
    )
