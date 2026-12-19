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
from flightdeck.stats.sprt import SprtState


async def sequential_test(
    executor: TrialExecutor, baseline: str, candidate: str, keys: Sequence[TrialKey], settings: GateSettings
) -> tuple[Tally, Conclusion]:
    """One candidate trial at a time (plus its baseline when none is recorded),
    stopping at the first SPRT crossing, a safety regression or the budget.

    Budget exhaustion is inconclusive, never pass (I6): a truncated SPRT that has
    not crossed B has not shown the candidate is no worse at the stated beta.
    """
    sprt = settings.sprt()
    tally, state = Tally(), sprt.state(0, 0)
    for key in round_robin(keys):
        if tally.trials >= settings.budget_trials:
            break
        tally = tally.add(await run_pair(executor, baseline, candidate, key))
        state = sprt.state(tally.regressions, tally.improvements)
        if tally.safety.regressed:
            return tally, safety_conclusion(tally, state)
        if state.decision is not TestDecision.UNDECIDED:
            return tally, _decided(state, tally)
    return tally, _undecided(state, tally, settings)


def _decided(state: SprtState, tally: Tally) -> Conclusion:
    decision = to_decision(state.decision)
    bound = "upper" if decision is Decision.REGRESSION else "lower"
    reason = (
        f"sprt crossed the {bound} bound (llr {state.llr:.3f}, bounds {state.lower:.3f} and "
        f"{state.upper:.3f}) after {tally.trials} candidate trials with {state.regressions} "
        f"regressions and {state.improvements} improvements; {tally.excluded_note}"
    )
    return Conclusion(decision=decision, reason=reason, driving=driving_for(decision, tally), sprt=state)


def _undecided(state: SprtState, tally: Tally, settings: GateSettings) -> Conclusion:
    if tally.trials >= settings.budget_trials:
        why = f"budget of {settings.budget_trials} candidate trials spent"
    else:
        why = f"every key used ({tally.trials} candidate trials)"
    reason = (
        f"{why} before the sprt decided (llr {state.llr:.3f}, {state.regressions} regressions, "
        f"{state.improvements} improvements); {tally.excluded_note}"
    )
    decision = Decision.INCONCLUSIVE
    return Conclusion(decision=decision, reason=reason, driving=driving_for(decision, tally), sprt=state)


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
