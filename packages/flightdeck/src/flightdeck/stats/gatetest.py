"""The gate's combined sequential decision, for one run or for arrays of runs.

At each paired trial: regression if the discordant-pair SPRT reaches its upper
bound; otherwise pass if the discordant-pair SPRT reaches its lower bound or
the no-regression test accepts H_ok; otherwise continue. Regression is checked
first so a step that crosses both is never a pass. (Safety violations are
decided by the gate before this test is consulted.)

A pass is also deferred until the run has minimum coverage (``defer_pass``):
in the gate, one paired trial in every (task, fault plan) stratum; in the Monte
Carlo validation, a minimum number of pairs. Regression is never deferred.

The Monte Carlo validation calls ``codes`` on (streams, trials) arrays and the
gate calls ``state`` after each pair: the same code decides both.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from flightdeck.stats.decision import TestDecision
from flightdeck.stats.noregression import NoRegressionSprt, NoRegressionState
from flightdeck.stats.sprt import CodeArray, IntArray, Sprt, SprtState

type BoolArray = npt.NDArray[np.bool_]


def defer_pass(codes: CodeArray, allowed: BoolArray) -> CodeArray:
    """Turn a pass into a continue where ``allowed`` is false; keep everything else.

    Deferring a pass to a later trial can only lower the chance of passing a
    regression, and it never touches a rejection (docs/ADR/0012).
    """
    deferred = (codes == TestDecision.NO_REGRESSION) & ~allowed
    result: CodeArray = np.where(deferred, np.int8(TestDecision.UNDECIDED), codes).astype(np.int8)
    return result


@dataclass(frozen=True, slots=True)
class GateTestState:
    discordant: SprtState
    no_regression: NoRegressionState
    decision: TestDecision


@dataclass(frozen=True, slots=True)
class GateTest:
    discordant: Sprt
    no_regression: NoRegressionSprt

    @classmethod
    def from_effect(cls, *, alpha: float, beta: float, min_effect: float) -> GateTest:
        return cls(
            discordant=Sprt.from_effect(alpha=alpha, beta=beta, min_effect=min_effect),
            no_regression=NoRegressionSprt(beta=beta, min_effect=min_effect),
        )

    def codes(self, regressions: IntArray, improvements: IntArray, pairs: IntArray) -> CodeArray:
        first = self.discordant.codes(self.discordant.llr(regressions, improvements))
        second = self.no_regression.codes(self.no_regression.llr(regressions, pairs))
        passed = (first == TestDecision.NO_REGRESSION) | (second == TestDecision.NO_REGRESSION)
        result: CodeArray = np.where(
            first == TestDecision.REGRESSION,
            np.int8(TestDecision.REGRESSION),
            np.where(passed, np.int8(TestDecision.NO_REGRESSION), np.int8(TestDecision.UNDECIDED)),
        ).astype(np.int8)
        return result

    def state(self, regressions: int, improvements: int, pairs: int) -> GateTestState:
        code = self.codes(np.array([regressions]), np.array([improvements]), np.array([pairs]))
        return GateTestState(
            discordant=self.discordant.state(regressions, improvements),
            no_regression=self.no_regression.state(pairs, regressions),
            decision=TestDecision(int(code[0])),
        )
