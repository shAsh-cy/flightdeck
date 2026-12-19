"""Exact one-sided sign test on discordant pairs, for the fixed-n strategy.

Under H0 each discordant pair is a regression with probability 1/2, so the
number of regressions r among n discordant pairs is Binomial(n, 1/2) and the
p-value is P(X >= r). It is computed with exact integers.

Failing to reject is not evidence of no regression when n is small, so the
test also reports its power at q1 for the observed n: the result is
NO_REGRESSION only when the test did not reject and had at least 1 - beta power
to detect the minimum effect. Otherwise it is UNDECIDED. This is the fixed-n
counterpart of the SPRT's lower bound, and it is what lets the fixed-n strategy
honour I6 (never pass without a test completed at the stated error rates).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction

from flightdeck.stats.decision import TestDecision
from flightdeck.stats.errors import StatsError


@dataclass(frozen=True, slots=True)
class SignTestResult:
    regressions: int
    improvements: int
    p_value: float
    critical: int
    """Smallest regression count that rejects at alpha; n + 1 if none can."""
    power: float
    """P(reject) at q = q1 with this many discordant pairs."""
    decision: TestDecision


def upper_tail_half(regressions: int, discordant: int) -> float:
    """P(X >= regressions) for X ~ Binomial(discordant, 1/2), exactly."""
    if not 0 <= regressions <= discordant:
        raise StatsError(f"need 0 <= regressions <= discordant, got {regressions}, {discordant}")
    total = sum(math.comb(discordant, x) for x in range(regressions, discordant + 1))
    return float(Fraction(total, 2**discordant))


def critical_value(discordant: int, alpha: float) -> int:
    """Smallest c with P(X >= c) <= alpha under H0, or discordant + 1 if none."""
    # The tail grows as c falls, so walk down from the top and stop at the first
    # c whose tail is over alpha. Exact integers keep the comparison exact.
    limit = Fraction(alpha) * 2**discordant
    total = 0
    for c in range(discordant, -1, -1):
        total += math.comb(discordant, c)
        if total > limit:
            return c + 1
    return 0


def upper_tail(c: int, n: int, q: float) -> float:
    """P(X >= c) for X ~ Binomial(n, q), summed in log space to avoid overflow."""
    if c > n:
        return 0.0
    log_q, log_r = math.log(q), math.log1p(-q)
    terms = (
        math.lgamma(n + 1) - math.lgamma(x + 1) - math.lgamma(n - x + 1) + x * log_q + (n - x) * log_r
        for x in range(c, n + 1)
    )
    return min(1.0, math.fsum(math.exp(t) for t in terms))


def sign_test(regressions: int, improvements: int, *, alpha: float, beta: float, q1: float) -> SignTestResult:
    if regressions < 0 or improvements < 0:
        raise StatsError("discordant counts cannot be negative")
    n = regressions + improvements
    p_value = upper_tail_half(regressions, n)
    critical = critical_value(n, alpha)
    power = upper_tail(critical, n, q1)
    if p_value <= alpha:
        decision = TestDecision.REGRESSION
    elif power >= 1.0 - beta:
        decision = TestDecision.NO_REGRESSION
    else:
        decision = TestDecision.UNDECIDED
    return SignTestResult(
        regressions=regressions,
        improvements=improvements,
        p_value=p_value,
        critical=critical,
        power=power,
        decision=decision,
    )
