"""The no-regression test: a one-sided SPRT on the regression-pair rate.

The SPRT on discordant pairs never moves when the candidate behaves like the
baseline, so on its own an unchanged candidate could never pass. This test
counts every pair. Let r be the probability that a pair is a regression
(baseline passed, candidate failed). If the candidate's success rate is lower
by delta, then
    r = P(B pass, C fail) >= P(C fail) - P(B fail) = delta
whatever the baseline rate and whatever the within-pair correlation, because
P(C fail) = P(B fail, C fail) + P(B pass, C fail) <= P(B fail) + r.

The test is H_reg r = min_effect against H_ok r = min_effect / 4, on the
likelihood ratio L(H_ok) / L(H_reg). It accepts H_ok, and the gate passes, when
    llr >= log(1 / beta).
It has no boundary for accepting H_reg: failing to accept H_ok only means the
run continues. For any r >= min_effect the likelihood ratio is a nonnegative
supermartingale (its expected step factor is 1 at r = min_effect and falls as r
grows), so Ville's inequality gives
    P(llr ever reaches log(1 / beta) | r >= min_effect) <= beta
exactly, with any stopping or truncation. Wald's two-boundary threshold
log((1 - alpha) / beta) would only give beta / (1 - alpha), so it is not used.
The test only adds pass decisions; it cannot raise the regression test's type I
error, since stopping a run early can only remove rejections.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from flightdeck.stats.decision import TestDecision
from flightdeck.stats.errors import StatsError
from flightdeck.stats.sprt import BernoulliRatio, CodeArray, FloatArray, IntArray, crossing_codes

OK_FRACTION = 0.25
"""H_ok is r = min_effect * OK_FRACTION."""


@dataclass(frozen=True, slots=True)
class NoRegressionState:
    """Field names match contracts.results.NoRegressionState, plus the decision."""

    pairs: int
    regressions: int
    llr: float
    accept_ok: float
    decision: TestDecision


@dataclass(frozen=True, slots=True)
class NoRegressionSprt:
    beta: float
    min_effect: float

    def __post_init__(self) -> None:
        if not 0.0 < self.beta < 1.0:
            raise StatsError(f"beta must be in (0, 1), got {self.beta}")
        if not 0.0 < self.min_effect < 1.0:
            raise StatsError(f"minimum effect must be in (0, 1), got {self.min_effect}")

    @property
    def accept_ok(self) -> float:
        return math.log(1.0 / self.beta)

    def llr(self, regressions: IntArray, pairs: IntArray) -> FloatArray:
        """log L(H_ok) / L(H_reg) after ``regressions`` regression pairs among ``pairs``."""
        ratio = BernoulliRatio(null=self.min_effect, alt=self.min_effect * OK_FRACTION)
        return ratio.llr(regressions, pairs - regressions)

    def codes(self, llr: FloatArray) -> CodeArray:
        """NO_REGRESSION (-1) where H_ok is accepted, else UNDECIDED (0)."""
        result: CodeArray = -crossing_codes(llr, upper=self.accept_ok, lower=-math.inf)
        return result

    def state(self, pairs: int, regressions: int) -> NoRegressionState:
        if not 0 <= regressions <= pairs:
            raise StatsError(f"need 0 <= regressions <= pairs, got {regressions}, {pairs}")
        llr = self.llr(np.array([regressions]), np.array([pairs]))
        return NoRegressionState(
            pairs=pairs,
            regressions=regressions,
            llr=float(llr[0]),
            accept_ok=self.accept_ok,
            decision=TestDecision(int(self.codes(llr)[0])),
        )
