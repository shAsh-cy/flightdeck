"""Exact sign test against binomial tables and its power rule."""

from __future__ import annotations

import math

import pytest

from flightdeck.stats.decision import TestDecision
from flightdeck.stats.errors import StatsError
from flightdeck.stats.signtest import (
    clopper_pearson_upper,
    critical_value,
    fixed_sample_test,
    lower_tail,
    sign_test,
    upper_tail,
    upper_tail_half,
)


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
    result = sign_test(9, 1, alpha=0.05)
    assert result.p_value == pytest.approx(11 / 1024)
    assert result.critical == 9
    assert result.decision is TestDecision.REGRESSION


def test_a_sign_test_alone_never_accepts() -> None:
    assert sign_test(30, 30, alpha=0.05).decision is TestDecision.UNDECIDED
    assert sign_test(0, 0, alpha=0.05).decision is TestDecision.UNDECIDED


def test_negative_counts_are_rejected() -> None:
    with pytest.raises(StatsError):
        sign_test(-1, 2, alpha=0.05)


def test_lower_tail_matches_direct_summation() -> None:
    n, x, q = 25, 4, 0.2
    direct = sum(math.comb(n, k) * q**k * (1 - q) ** (n - k) for k in range(x + 1))
    assert lower_tail(x, n, q) == pytest.approx(direct, rel=1e-10)
    assert lower_tail(n, n, q) == pytest.approx(1.0)


@pytest.mark.parametrize(
    ("x", "n", "level", "expected"),
    [
        # Zero successes: 1 - (1 - level)^(1/n), the closed form.
        (0, 10, 0.8, 1 - 0.2 ** (1 / 10)),
        (0, 384, 0.8, 1 - 0.2 ** (1 / 384)),
        (0, 30, 0.95, 1 - 0.05 ** (1 / 30)),
        # One of one: upper bound 1.
        (1, 1, 0.8, 1.0),
    ],
)
def test_clopper_pearson_closed_forms(x: int, n: int, level: float, expected: float) -> None:
    assert clopper_pearson_upper(x, n, level) == pytest.approx(expected, rel=1e-9)


def test_clopper_pearson_inverts_the_binomial_tail() -> None:
    bound = clopper_pearson_upper(7, 40, 0.8)
    assert lower_tail(7, 40, bound) == pytest.approx(0.2, abs=1e-9)
    with pytest.raises(StatsError):
        clopper_pearson_upper(5, 4, 0.8)


def test_fixed_sample_test_routes() -> None:
    unchanged = fixed_sample_test(0, 0, 384, alpha=0.05, beta=0.2, min_effect=0.2)
    assert unchanged.decision is TestDecision.NO_REGRESSION
    assert unchanged.upper_bound == pytest.approx(1 - 0.2 ** (1 / 384))
    few = fixed_sample_test(0, 0, 7, alpha=0.05, beta=0.2, min_effect=0.2)
    # 0.8^7 = 0.21 >= beta: seven clean pairs are not enough, eight are.
    assert few.decision is TestDecision.UNDECIDED
    assert (
        fixed_sample_test(0, 0, 8, alpha=0.05, beta=0.2, min_effect=0.2).decision
        is TestDecision.NO_REGRESSION
    )
    regressed = fixed_sample_test(9, 1, 40, alpha=0.05, beta=0.2, min_effect=0.2)
    assert regressed.decision is TestDecision.REGRESSION
    many = fixed_sample_test(40, 40, 100, alpha=0.05, beta=0.2, min_effect=0.2)
    assert many.decision is TestDecision.UNDECIDED
    assert many.upper_bound >= 0.2
    with pytest.raises(StatsError):
        fixed_sample_test(3, 3, 5, alpha=0.05, beta=0.2, min_effect=0.2)
    assert fixed_sample_test(0, 0, 0, alpha=0.05, beta=0.2, min_effect=0.2).decision is TestDecision.UNDECIDED


@pytest.mark.parametrize(("x", "n"), [(0, 8), (2, 30), (10, 100), (5, 40)])
def test_fixed_rule_agrees_with_the_bound(x: int, n: int) -> None:
    result = fixed_sample_test(x, x, n + x, alpha=0.05, beta=0.2, min_effect=0.2)
    assert result.sign.decision is TestDecision.UNDECIDED
    assert (result.decision is TestDecision.NO_REGRESSION) == (result.upper_bound < 0.2)
