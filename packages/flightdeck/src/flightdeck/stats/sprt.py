"""A sequential probability ratio test on discordant pairs.

A pair is (baseline outcome, candidate outcome) for one trial key. Concordant
pairs (both pass, both fail) carry no information about which agent is better.
Conditional on a pair being discordant, let q be the probability that it is a
regression (baseline passed, candidate failed). With no regression q = 0.5
whatever the success rates and whatever the within-pair correlation, because a
shift in correlation removes equal mass from both discordant cells. So the test
of H0 q = 0.5 has the same null distribution under every nuisance parameter,
which is what makes a single pair of bounds valid across tasks and fault plans.

H1 is q = q1 > 0.5, the smallest q that any drop of at least the minimum
effect can produce (worst_case_q1), whatever the tasks, rates and correlation.
After r regressions and i improvements the log likelihood ratio is
    llr = r log(2 q1) + i log(2 (1 - q1)).
The bounds are A = log(1 / alpha) and B = log(beta), not Wald's
log((1 - beta) / alpha) and log(beta / (1 - alpha)). The gate defers a pass until
every stratum has been sampled and keeps watching for a rejection meanwhile, so
it does not stop at the first crossing. Under H0 the likelihood ratio is a
nonnegative martingale, and Ville's inequality gives
    P(llr ever reaches A | H0) <= exp(-A) = alpha
for any stopping, continuation or truncation. Under any q >= q1 the inverse ratio
is a nonnegative supermartingale, so P(llr ever reaches B) <= exp(B) = beta.
Wald's bounds only give alpha / (1 - beta) and beta / (1 - alpha) under such
continuation; E3 measured type I error of 0.050 with them and deferred passes.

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


def worst_case_q1(min_effect: float) -> float:
    """The smallest q that an average drop of ``min_effect`` can produce: (1 + delta) / 2.

    With r and i the probabilities that a pair is a regression or an improvement,
    the average drop is r - i and q = r / (r + i) = 1/2 + (r - i) / (2 (r + i)).
    Since r + i <= 1, a drop of at least delta gives q >= (1 + delta) / 2 for any
    baseline rate, any within-pair correlation and any mixture of tasks changed
    unevenly (0.6 at delta = 0.2). So the acceptance of H0 keeps its type II error
    at most beta with no assumption about how the drop is spread.

    The earlier choice, (1 + delta)^2 / ((1 + delta)^2 + (1 - delta)^2) = 9/13, is the
    minimum only for an even drop with independent outcomes. A mixture (half the
    tasks up 0.6 from 0.2, half down from 1.0 to 0.0) has q = 0.62 and passed 0.42 of
    runs; negative correlation also lowers q below it (docs/ADR/0012, addendum).
    """
    if not 0.0 < min_effect < 1.0:
        raise StatsError(f"minimum effect must be in (0, 1), got {min_effect}")
    return (1.0 + min_effect) / 2.0


@dataclass(frozen=True, slots=True)
class BernoulliRatio:
    """Log likelihood ratio of Bernoulli(alt) to Bernoulli(null) after hits and misses.

    The one likelihood computation behind both of the gate's sequential tests.
    """

    null: float
    alt: float

    def llr(self, hits: IntArray, misses: IntArray) -> FloatArray:
        hit = math.log(self.alt / self.null)
        miss = math.log((1.0 - self.alt) / (1.0 - self.null))
        result: FloatArray = hits * hit + misses * miss
        return result


def crossing_codes(llr: FloatArray, *, upper: float, lower: float) -> CodeArray:
    """1 where llr is at or above ``upper``, -1 at or below ``lower``, else 0."""
    above = (llr >= upper).astype(np.int8)
    below = (llr <= lower).astype(np.int8)
    result: CodeArray = above - below
    return result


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
    def from_effect(cls, *, alpha: float, beta: float, min_effect: float) -> Sprt:
        """The gate's test: H1 sized at the worst-case q for ``min_effect``."""
        return cls(alpha=alpha, beta=beta, q1=worst_case_q1(min_effect))

    @property
    def upper(self) -> float:
        """A = log(1 / alpha): crossing it rejects H0 (regression)."""
        return math.log(1.0 / self.alpha)

    @property
    def lower(self) -> float:
        """B = log(beta): crossing it accepts H0 (no regression)."""
        return math.log(self.beta)

    def llr(self, regressions: IntArray, improvements: IntArray) -> FloatArray:
        """Log likelihood ratio of H1 to H0 after the given discordant counts."""
        return BernoulliRatio(null=0.5, alt=self.q1).llr(regressions, improvements)

    def codes(self, llr: FloatArray) -> CodeArray:
        """TestDecision values for each LLR: 1 at or above A, -1 at or below B, else 0."""
        return crossing_codes(llr, upper=self.upper, lower=self.lower)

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
