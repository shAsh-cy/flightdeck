"""The fixed-n strategy: every key with trial index below n, then one exact test."""

from __future__ import annotations

from collections.abc import Sequence

from flightdeck.contracts.ports import TrialExecutor, TrialKey
from flightdeck.contracts.results import GateResult, Strategy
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
from flightdeck.gate.sequential import task_count
from flightdeck.gate.settings import GateSettings
from flightdeck.gate.tally import Tally
from flightdeck.stats.signtest import sign_test


class FixedN:
    """contracts.ports.GateStrategy: n paired trials per task and fault plan, then the
    exact one-sided sign test on the discordant pairs.

    The SPRT state in the result is descriptive (it carries the discordant counts);
    the decision comes from the sign test, which passes only when it did not reject
    and had power at least 1 - beta at q1 (flightdeck.stats.signtest).
    """

    def __init__(self, settings: GateSettings) -> None:
        self._settings = settings

    @property
    def strategy(self) -> Strategy:
        return Strategy.FIXED_N

    async def decide(
        self, executor: TrialExecutor, baseline: str, candidate: str, keys: Sequence[TrialKey]
    ) -> GateResult:
        selected = round_robin([k for k in keys if k.trial < self._settings.fixed_n])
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
        sprt = self._settings.sprt()
        state = sprt.state(tally.regressions, tally.improvements)
        if tally.safety.regressed:
            return safety_conclusion(tally, state)
        test = sign_test(
            tally.regressions,
            tally.improvements,
            alpha=self._settings.alpha,
            beta=self._settings.beta,
            q1=sprt.q1,
        )
        decision = to_decision(test.decision)
        reason = (
            f"exact sign test after {tally.trials} candidate trials: {test.regressions} regressions, "
            f"{test.improvements} improvements, one-sided p {test.p_value:.4g}, power at q1 "
            f"{test.power:.3f}; {tally.excluded_note}"
        )
        return Conclusion(decision=decision, reason=reason, driving=driving_for(decision, tally), sprt=state)
