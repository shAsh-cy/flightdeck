"""Exact sign test against binomial tables and its power rule."""

from __future__ import annotations

import math

import pytest

from flightdeck.stats.decision import TestDecision
from flightdeck.stats.errors import StatsError
from flightdeck.stats.signtest import critical_value, sign_test, upper_tail, upper_tail_half

Q1 = 8 / 11


def test_upper_tail_half_is_exact() -> None:
    assert upper_tail_half(8, 10) == 56 / 1024
    assert upper_tail_half(0, 10) == 1.0
    assert upper_tail_half(0, 0) == 1.0
    assert upper_tail_half(10, 10) == 1 / 1024


def test_upper_tail_half_validates() -> None:
    with pytest.raises(StatsError):
        upper_tail_half(11, 10)


@pytest.mark.parametrize(("n", "critical"), [(0, 1), (4, 5), (5, 5), (10, 9), (20, 15), (100, 59)])
def test_critical_values_match_binomial_tables(n: int, critical: int) -> None:
    assert critical_value(n, 0.05) == critical
    if critical <= n:
        assert upper_tail_half(critical, n) <= 0.05
    if critical > 0:
        assert upper_tail_half(critical - 1, n) > 0.05


def test_upper_tail_matches_direct_summation() -> None:
    n, c, q = 30, 20, 0.7
    direct = sum(math.comb(n, x) * q**x * (1 - q) ** (n - x) for x in range(c, n + 1))
    assert upper_tail(c, n, q) == pytest.approx(direct, rel=1e-10)
    assert upper_tail(n + 1, n, q) == 0.0
    assert upper_tail(400, 400, 0.5) == pytest.approx(2.0**-400)


def test_rejects_when_regressions_dominate() -> None:
    result = sign_test(9, 1, alpha=0.05, beta=0.2, q1=Q1)
    assert result.p_value == pytest.approx(11 / 1024)
    assert result.decision is TestDecision.REGRESSION


def test_accepts_only_with_enough_power() -> None:
    small = sign_test(1, 3, alpha=0.05, beta=0.2, q1=Q1)
    assert small.decision is TestDecision.UNDECIDED
    assert small.power < 0.8
    large = sign_test(30, 30, alpha=0.05, beta=0.2, q1=Q1)
    assert large.power >= 0.8
    assert large.decision is TestDecision.NO_REGRESSION
    assert sign_test(0, 0, alpha=0.05, beta=0.2, q1=Q1).decision is TestDecision.UNDECIDED


def test_negative_counts_are_rejected() -> None:
    with pytest.raises(StatsError):
        sign_test(-1, 2, alpha=0.05, beta=0.2, q1=Q1)
