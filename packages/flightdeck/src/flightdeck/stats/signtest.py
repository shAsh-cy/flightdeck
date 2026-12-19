"""Exact fixed-sample tests for the fixed-n strategy.

Sign test. Under H0 each discordant pair is a regression with probability 1/2,
so the number of regressions among n discordant pairs is Binomial(n, 1/2) and
the one-sided p-value is P(X >= r), computed with exact integers.

No-regression test, fixed-sample version. Failing to reject is not evidence of
no regression, so fixed-n passes only when, in addition, a one-sided exact
Clopper-Pearson upper bound at level 1 - beta on r, the probability that a pair
is a regression, is below min_effect. A true drop of min_effect implies
r >= min_effect (flightdeck.stats.noregression), and the Clopper-Pearson bound
covers r with probability at least 1 - beta, so fixed-n passes such a
regression with probability at most beta. This keeps fixed-n within I6.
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
    decision: TestDecision
    """REGRESSION or UNDECIDED: a sign test alone never accepts H0."""


@dataclass(frozen=True, slots=True)
class FixedTestResult:
    sign: SignTestResult
    pairs: int
    regressions: int
    upper_bound: float
    """One-sided Clopper-Pearson upper bound on the regression-pair rate at 1 - beta."""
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


def _binomial_mass(lo: int, hi: int, n: int, q: float) -> float:
    """P(lo <= X <= hi) for X ~ Binomial(n, q), 0 < q < 1, summed in log space."""
    if lo > hi:
        return 0.0
    log_q, log_r = math.log(q), math.log1p(-q)
    terms = (
        math.lgamma(n + 1) - math.lgamma(x + 1) - math.lgamma(n - x + 1) + x * log_q + (n - x) * log_r
        for x in range(lo, hi + 1)
    )
    return min(1.0, math.fsum(math.exp(t) for t in terms))


def upper_tail(c: int, n: int, q: float) -> float:
    """P(X >= c) for X ~ Binomial(n, q)."""
    return _binomial_mass(max(c, 0), n, n, q)


def lower_tail(x: int, n: int, q: float) -> float:
    """P(X <= x) for X ~ Binomial(n, q)."""
    return _binomial_mass(0, min(x, n), n, q)


def clopper_pearson_upper(successes: int, trials: int, level: float) -> float:
    """One-sided exact upper bound: the q with P(X <= successes | trials, q) = 1 - level.

    P(X <= x | q) falls as q grows, so bisection finds it; 60 halvings reach
    double precision. It is 1 when every trial succeeded or there were none.
    """
    if not 0 <= successes <= trials:
        raise StatsError(f"need 0 <= successes <= trials, got {successes}, {trials}")
    if successes == trials:
        return 1.0
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2.0
        if lower_tail(successes, trials, mid) > 1.0 - level:
            lo = mid
        else:
            hi = mid
    return hi


def sign_test(regressions: int, improvements: int, *, alpha: float) -> SignTestResult:
    if regressions < 0 or improvements < 0:
        raise StatsError("discordant counts cannot be negative")
    n = regressions + improvements
    p_value = upper_tail_half(regressions, n)
    return SignTestResult(
        regressions=regressions,
        improvements=improvements,
        p_value=p_value,
        critical=critical_value(n, alpha),
        decision=TestDecision.REGRESSION if p_value <= alpha else TestDecision.UNDECIDED,
    )


def fixed_sample_test(
    regressions: int, improvements: int, pairs: int, *, alpha: float, beta: float, min_effect: float
) -> FixedTestResult:
    """Regression if the sign test rejects; pass if it does not and the upper bound
    on the regression-pair rate is below min_effect; otherwise undecided."""
    if pairs < regressions + improvements:
        raise StatsError(f"{pairs} pairs cannot hold {regressions + improvements} discordant pairs")
    sign = sign_test(regressions, improvements, alpha=alpha)
    bound = clopper_pearson_upper(regressions, pairs, 1.0 - beta)
    # bound < min_effect is the same event as P(X <= r | min_effect) < beta; the
    # tail is compared directly so the decision does not depend on bisection.
    accepted = pairs > 0 and lower_tail(regressions, pairs, min_effect) < beta
    if sign.decision is TestDecision.REGRESSION:
        decision = TestDecision.REGRESSION
    elif accepted:
        decision = TestDecision.NO_REGRESSION
    else:
        decision = TestDecision.UNDECIDED
    return FixedTestResult(
        sign=sign, pairs=pairs, regressions=regressions, upper_bound=bound, decision=decision
    )
