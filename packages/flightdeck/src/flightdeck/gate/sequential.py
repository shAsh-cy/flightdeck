"""The sequential strategy: paired trials in seeded sampling order until the tests decide."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np

from flightdeck.contracts.ports import TrialExecutor, TrialKey
from flightdeck.contracts.results import Decision, GateResult, Strategy
from flightdeck.gate.keys import sampling_order, strata
from flightdeck.gate.pairs import run_pair
from flightdeck.gate.result import (
    Conclusion,
    Coverage,
    bounded_exclusions,
    build_result,
    driving_for,
    safety_conclusion,
    to_decision,
)
from flightdeck.gate.settings import GateSettings
from flightdeck.gate.tally import Tally
from flightdeck.stats.decision import TestDecision
from flightdeck.stats.gatetest import GateTestState, defer_pass


@dataclass(frozen=True, slots=True)
class Progress:
    """Coverage of the strata being tested, and the first trial a pass criterion held."""

    needed: frozenset[tuple[str, str]]
    covered: frozenset[tuple[str, str]] = frozenset()
    first_accept: int | None = None

    @property
    def complete(self) -> bool:
        return self.covered >= self.needed

    def after(self, key: TrialKey, *, counted: int, tally: Tally, state: GateTestState) -> Progress:
        """``counted`` is 1 when the pair entered the tests, 0 when it was excluded (I5)."""
        covered = self.covered | {(key.task, key.fault_plan)} if counted else self.covered
        accepted = state.decision is TestDecision.NO_REGRESSION and self.first_accept is None
        return replace(self, covered=covered, first_accept=tally.trials if accepted else self.first_accept)


async def sequential_test(
    executor: TrialExecutor, baseline: str, candidate: str, keys: Sequence[TrialKey], settings: GateSettings
) -> tuple[Tally, Conclusion]:
    """One candidate trial at a time (plus its baseline when none is recorded), in
    sampling order, stopping at the first decision of the combined test
    (flightdeck.stats.gatetest), a safety regression or the budget.

    A pass is deferred until every (task, fault plan) stratum among ``keys`` has a
    counted pair; regressions stop at once. Budget exhaustion is inconclusive,
    never pass (I6), and so is a pass with too many excluded pairs
    (result.bounded_exclusions).
    """
    test = settings.test()
    tally, state, progress = Tally(), test.state(0, 0, 0), Progress(needed=strata(keys))
    for key in sampling_order(keys, seed=settings.seed):
        if tally.trials >= settings.budget_trials:
            break
        before = tally.pairs
        tally = tally.add(await run_pair(executor, baseline, candidate, key))
        state = test.state(tally.regressions, tally.improvements, tally.pairs)
        progress = progress.after(key, counted=tally.pairs - before, tally=tally, state=state)
        if tally.safety.regressed:
            return tally, safety_conclusion(tally, state)
        allowed = np.array([progress.complete])
        decision = TestDecision(int(defer_pass(np.array([state.decision], dtype=np.int8), allowed)[0]))
        if decision is not TestDecision.UNDECIDED:
            return tally, bounded_exclusions(_decided(state, tally, progress), tally, settings)
    return tally, _undecided(state, tally, settings, progress)


def _decided(state: GateTestState, tally: Tally, progress: Progress) -> Conclusion:
    decision = to_decision(state.decision)
    sprt, noreg = state.discordant, state.no_regression
    if sprt.decision is not TestDecision.UNDECIDED:
        bound = "upper" if decision is Decision.REGRESSION else "lower"
        how = (
            f"sprt crossed the {bound} bound "
            f"(llr {sprt.llr:.3f}, bounds {sprt.lower:.3f} and {sprt.upper:.3f})"
        )
    else:
        how = (
            f"no-regression test accepted "
            f"(llr {noreg.llr:.3f} >= {noreg.accept_ok:.3f} over {noreg.pairs} pairs)"
        )
    reason = (
        f"{how} after {tally.trials} candidate trials with {sprt.regressions} regressions "
        f"and {sprt.improvements} improvements{_deferral_note(progress)}"
    )
    return _conclusion(decision, reason, state, tally)


def _deferral_note(progress: Progress) -> str:
    if progress.first_accept is None:
        return ""
    return (
        f"; a pass criterion was first met after {progress.first_accept} candidate trials and the "
        f"run continued until every task and fault plan had a paired trial"
    )


def _undecided(state: GateTestState, tally: Tally, settings: GateSettings, progress: Progress) -> Conclusion:
    if tally.trials >= settings.budget_trials:
        why = f"budget of {settings.budget_trials} candidate trials spent"
    else:
        why = f"every key used ({tally.trials} candidate trials)"
    sprt = state.discordant
    reason = (
        f"{why} before either test decided (sprt llr {sprt.llr:.3f}, no-regression llr "
        f"{state.no_regression.llr:.3f}, {sprt.regressions} regressions, {sprt.improvements} improvements)"
        f"{_coverage_note(progress)}"
    )
    return _conclusion(Decision.INCONCLUSIVE, reason, state, tally)


def _coverage_note(progress: Progress) -> str:
    if progress.complete:
        return ""
    missing = len(progress.needed - progress.covered)
    return f"; {missing} of {len(progress.needed)} task and fault plan strata untested"


def _conclusion(decision: Decision, reason: str, state: GateTestState, tally: Tally) -> Conclusion:
    return Conclusion(
        decision=decision,
        reason=reason,
        driving=driving_for(decision, tally),
        sprt=state.discordant,
        no_regression=state.no_regression,
    )


def task_count(keys: Sequence[TrialKey]) -> int:
    return len({k.task for k in keys})


class Sequential:
    """contracts.ports.GateStrategy: the sequential tests over every key in sampling order."""

    def __init__(self, settings: GateSettings) -> None:
        self._settings = settings

    @property
    def strategy(self) -> Strategy:
        return Strategy.SEQUENTIAL

    async def decide(
        self, executor: TrialExecutor, baseline: str, candidate: str, keys: Sequence[TrialKey]
    ) -> GateResult:
        tally, conclusion = await sequential_test(executor, baseline, candidate, keys, self._settings)
        tasks = task_count(keys)
        return build_result(
            self.strategy, self._settings, tally, conclusion, Coverage(total=tasks, live=tasks)
        )
