"""Cohen's kappa against textbook values."""

from __future__ import annotations

import pytest

from flightdeck.stats.agreement import cohen_kappa
from flightdeck.stats.errors import StatsError, UndefinedKappaError


def test_textbook_two_by_two() -> None:
    # 50 items: yes/yes 20, yes/no 5, no/yes 10, no/no 15. p_o = 0.7, p_e = 0.5, kappa = 0.4.
    a = ["yes"] * 25 + ["no"] * 25
    b = ["yes"] * 20 + ["no"] * 5 + ["yes"] * 10 + ["no"] * 15
    assert cohen_kappa(a, b) == pytest.approx(0.4)


def test_three_labels() -> None:
    # Hand computed: p_o = 6/9, marginals a (3,3,3), b (4,2,3); p_e = (12+6+9)/81 = 1/3.
    a = ["x", "x", "x", "y", "y", "y", "z", "z", "z"]
    b = ["x", "x", "y", "y", "y", "x", "z", "z", "x"]
    assert cohen_kappa(a, b) == pytest.approx((6 / 9 - 1 / 3) / (1 - 1 / 3))


def test_perfect_and_opposite_agreement() -> None:
    assert cohen_kappa([0, 1, 0, 1], [0, 1, 0, 1]) == pytest.approx(1.0)
    assert cohen_kappa([0, 1, 0, 1], [1, 0, 1, 0]) == pytest.approx(-1.0)


def test_kappa_is_symmetric() -> None:
    a, b = [1, 1, 0, 2, 2, 0], [1, 0, 0, 2, 1, 0]
    assert cohen_kappa(a, b) == pytest.approx(cohen_kappa(b, a))


def test_invalid_inputs() -> None:
    with pytest.raises(StatsError):
        cohen_kappa([1, 2], [1])
    with pytest.raises(StatsError):
        cohen_kappa([], [])
    with pytest.raises(UndefinedKappaError):
        cohen_kappa(["a", "a"], ["a", "a"])
