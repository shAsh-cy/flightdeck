"""The fixed-n strategy: every key with trial index below n, then one exact test."""

from __future__ import annotations

from collections.abc import Sequence

from flightdeck.contracts.ports import TrialExecutor, TrialKey
from flightdeck.contracts.results import GateResult, Strategy
from flightdeck.gate.keys import sampling_order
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
from flightdeck.gate.sequential import task_count
from flightdeck.gate.settings import GateSettings
from flightdeck.gate.tally import Tally
from flightdeck.stats.signtest import fixed_sample_test


class FixedN:
    """contracts.ports.GateStrategy: n paired trials per task and fault plan, then
    fixed-sample tests (flightdeck.stats.signtest.fixed_sample_test).

    Regression if the exact sign test on discordant pairs rejects; pass if it does
    not and the Clopper-Pearson upper bound on the regression-pair rate is below
    min_effect and at most settings.max_excluded_fraction of the trials were
    excluded; otherwise inconclusive. The two SPRT states in the result are
    descriptive: they carry the counts, not the decision.
    """

    def __init__(self, settings: GateSettings) -> None:
        self._settings = settings

    @property
    def strategy(self) -> Strategy:
        return Strategy.FIXED_N

    async def decide(
        self, executor: TrialExecutor, baseline: str, candidate: str, keys: Sequence[TrialKey]
    ) -> GateResult:
        selected = sampling_order(
            [k for k in keys if k.trial < self._settings.fixed_n], seed=self._settings.seed
        )
        tally = Tally()
        for key in selected:
            tally = tally.add(await run_pair(executor, baseline, candidate, key))
            if tally.safety.regressed:
                break
        tasks = task_count(selected)
        return build_result(
            self.strategy, self._settings, tally, self._conclude(tally), Coverage(total=tasks, live=tasks)
        )

    def _conclude(self, tally: Tally) -> Conclusion:
        settings = self._settings
        state = settings.test().state(tally.regressions, tally.improvements, tally.pairs)
        if tally.safety.regressed:
            return safety_conclusion(tally, state)
        test = fixed_sample_test(
            tally.regressions,
            tally.improvements,
            tally.pairs,
            alpha=settings.alpha,
            beta=settings.beta,
            min_effect=settings.min_effect,
        )
        decision = to_decision(test.decision)
        reason = (
            f"exact tests after {tally.trials} candidate trials: sign test on {test.sign.regressions} "
            f"regressions and {test.sign.improvements} improvements, one-sided p {test.sign.p_value:.4g}; "
            f"regression-pair rate upper bound {test.upper_bound:.4f} at level {1 - settings.beta:g} "
            f"over {test.pairs} pairs"
        )
        conclusion = Conclusion(
            decision=decision,
            reason=reason,
            driving=driving_for(decision, tally),
            sprt=state.discordant,
            no_regression=state.no_regression,
        )
        return bounded_exclusions(conclusion, tally, settings)
