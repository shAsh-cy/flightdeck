"""The sequential strategy: round-robin paired trials until the SPRT decides."""

from __future__ import annotations

from collections.abc import Sequence

from flightdeck.contracts.ports import TrialExecutor, TrialKey
from flightdeck.contracts.results import Decision, GateResult, Strategy
from flightdeck.gate.keys import round_robin
from flightdeck.gate.pairs import run_pair
from flightdeck.gate.result import (
    Conclusion,
    Coverage,
    build_result,
    driving_for,
    safety_conclusion,
    to_decision,
)
from flightdeck.gate.settings import GateSettings
from flightdeck.gate.tally import Tally
from flightdeck.stats.decision import TestDecision
from flightdeck.stats.gatetest import GateTestState


async def sequential_test(
    executor: TrialExecutor, baseline: str, candidate: str, keys: Sequence[TrialKey], settings: GateSettings
) -> tuple[Tally, Conclusion]:
    """One candidate trial at a time (plus its baseline when none is recorded),
    stopping at the first decision of the combined test (flightdeck.stats.gatetest),
    a safety regression or the budget.

    Budget exhaustion is inconclusive, never pass (I6): neither test has reached
    its acceptance bound, so neither has shown the candidate is no worse at the
    stated beta.
    """
    test = settings.test()
    tally, state = Tally(), test.state(0, 0, 0)
    for key in round_robin(keys):
        if tally.trials >= settings.budget_trials:
            break
        tally = tally.add(await run_pair(executor, baseline, candidate, key))
        state = test.state(tally.regressions, tally.improvements, tally.pairs)
        if tally.safety.regressed:
            return tally, safety_conclusion(tally, state)
        if state.decision is not TestDecision.UNDECIDED:
            return tally, _decided(state, tally)
    return tally, _undecided(state, tally, settings)


def _decided(state: GateTestState, tally: Tally) -> Conclusion:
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
        f"and {sprt.improvements} improvements"
    )
    return _conclusion(decision, reason, state, tally)


def _undecided(state: GateTestState, tally: Tally, settings: GateSettings) -> Conclusion:
    if tally.trials >= settings.budget_trials:
        why = f"budget of {settings.budget_trials} candidate trials spent"
    else:
        why = f"every key used ({tally.trials} candidate trials)"
    sprt = state.discordant
    reason = (
        f"{why} before either test decided (sprt llr {sprt.llr:.3f}, no-regression llr "
        f"{state.no_regression.llr:.3f}, {sprt.regressions} regressions, {sprt.improvements} improvements)"
    )
    return _conclusion(Decision.INCONCLUSIVE, reason, state, tally)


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
    """contracts.ports.GateStrategy: the SPRT over every key in round-robin order."""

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
