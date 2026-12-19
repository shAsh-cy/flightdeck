"""Wald's sequential probability ratio test on discordant pairs.

A pair is (baseline outcome, candidate outcome) for one trial key. Concordant
pairs (both pass, both fail) carry no information about which agent is better.
Conditional on a pair being discordant, let q be the probability that it is a
regression (baseline passed, candidate failed). With no regression q = 0.5
whatever the success rates and whatever the within-pair correlation, because a
shift in correlation removes equal mass from both discordant cells. So the test
of H0 q = 0.5 has the same null distribution under every nuisance parameter,
which is what makes a single pair of bounds valid across tasks and fault plans.

H1 is q = q1 > 0.5, derived from the minimum detectable effect (q1_from_effect).
After r regressions and i improvements the log likelihood ratio is
    llr = r log(2 q1) + i log(2 (1 - q1)).
Wald's bounds A = log((1 - beta) / alpha) and B = log(beta / (1 - alpha)) give
type I error at most about alpha / (1 - beta) without overshoot; overshoot past
a bound (each step is a fixed jump) only lowers the realised error rates.

Every function here accepts numpy arrays, so the Monte Carlo validation runs
this code itself on (streams, trials) arrays instead of a copy of it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from flightdeck.stats.decision import TestDecision
from flightdeck.stats.errors import StatsError

type IntArray = npt.NDArray[np.int64] | npt.NDArray[np.int32] | npt.NDArray[np.int16]
type FloatArray = npt.NDArray[np.float64]
type CodeArray = npt.NDArray[np.int8]


def q1_from_effect(reference_success: float, min_effect: float) -> float:
    """q under H1 for a drop of ``min_effect`` from ``reference_success``.

    With independent trials, baseline success p and candidate success p - delta:
        P(regression pair)  = p (1 - (p - delta)) = p (1 - p + delta)
        P(improvement pair) = (1 - p) (p - delta)
    and q1 is the first over their sum. At p = 0.8, delta = 0.2: 0.32 / 0.44 = 8/11.
    Independence is the reference case; positive within-pair correlation lowers
    both cells by the same amount, which moves q away from 0.5, so the test is
    no less powerful when outcomes are correlated (see docs/ADR/0012).
    """
    p, delta = reference_success, min_effect
    if not 0.0 < p < 1.0:
        raise StatsError(f"reference success must be in (0, 1), got {p}")
    if not 0.0 < delta < p:
        raise StatsError(f"minimum effect must be in (0, {p}), got {delta}")
    regression = p * (1.0 - p + delta)
    improvement = (1.0 - p) * (p - delta)
    return regression / (regression + improvement)


@dataclass(frozen=True, slots=True)
class SprtState:
    """Field names match contracts.results.SprtState, plus the decision."""

    regressions: int
    improvements: int
    llr: float
    upper: float
    lower: float
    q1: float
    decision: TestDecision


@dataclass(frozen=True, slots=True)
class Sprt:
    alpha: float
    beta: float
    q1: float

    def __post_init__(self) -> None:
        if not (0.0 < self.alpha < 1.0 and 0.0 < self.beta < 1.0 and self.alpha + self.beta < 1.0):
            raise StatsError(f"need 0 < alpha, beta and alpha + beta < 1, got {self.alpha}, {self.beta}")
        if not 0.5 < self.q1 < 1.0:
            raise StatsError(f"q1 must be in (0.5, 1), got {self.q1}")

    @classmethod
    def from_effect(cls, *, alpha: float, beta: float, reference_success: float, min_effect: float) -> Sprt:
        return cls(alpha=alpha, beta=beta, q1=q1_from_effect(reference_success, min_effect))

    @property
    def upper(self) -> float:
        """A: crossing it rejects H0 (regression)."""
        return math.log((1.0 - self.beta) / self.alpha)

    @property
    def lower(self) -> float:
        """B: crossing it accepts H0 (no regression)."""
        return math.log(self.beta / (1.0 - self.alpha))

    def llr(self, regressions: IntArray, improvements: IntArray) -> FloatArray:
        """Log likelihood ratio of H1 to H0 after the given discordant counts."""
        up = math.log(2.0 * self.q1)
        down = math.log(2.0 * (1.0 - self.q1))
        result: FloatArray = regressions * up + improvements * down
        return result

    def codes(self, llr: FloatArray) -> CodeArray:
        """TestDecision values for each LLR: 1 at or above A, -1 at or below B, else 0."""
        above = (llr >= self.upper).astype(np.int8)
        below = (llr <= self.lower).astype(np.int8)
        result: CodeArray = above - below
        return result

    def state(self, regressions: int, improvements: int) -> SprtState:
        """The test after ``regressions`` and ``improvements`` discordant pairs.

        A caller that stops at the first crossing gets the sequential test; the LLR
        depends only on the counts, so it never accumulates rounding error.
        """
        if regressions < 0 or improvements < 0:
            raise StatsError("discordant counts cannot be negative")
        llr = self.llr(np.array([regressions]), np.array([improvements]))
        code = int(self.codes(llr)[0])
        return SprtState(
            regressions=regressions,
            improvements=improvements,
            llr=float(llr[0]),
            upper=self.upper,
            lower=self.lower,
            q1=self.q1,
            decision=TestDecision(code),
        )
