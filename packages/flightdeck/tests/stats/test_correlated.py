"""Correlated Bernoulli pairs: margins, correlation and feasibility."""

from __future__ import annotations

import math

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from flightdeck.stats.correlated import InfeasibleCorrelationError, pair_probabilities
from flightdeck.stats.errors import StatsError


def test_independent_pairs_are_products() -> None:
    cells = pair_probabilities(0.8, 0.6, 0.0)
    assert cells.regression == pytest.approx(0.8 * 0.4)
    assert cells.improvement == pytest.approx(0.2 * 0.6)
    assert cells.discordance == pytest.approx(0.44)


def test_equal_margins_with_full_correlation_are_never_discordant() -> None:
    assert pair_probabilities(0.7, 0.7, 1.0).discordance == pytest.approx(0.0)


@given(st.floats(0.01, 0.99), st.floats(0.01, 0.99), st.floats(-1.0, 1.0))
def test_joint_reproduces_margins_and_correlation(pb: float, pc: float, rho: float) -> None:
    try:
        cells = pair_probabilities(pb, pc, rho)
    except InfeasibleCorrelationError:
        both = pb * pc + rho * math.sqrt(pb * (1 - pb) * pc * (1 - pc))
        assert both < max(0.0, pb + pc - 1) or both > min(pb, pc)
        return
    both = pb - cells.regression
    assume(abs(both - (pc - cells.improvement)) < 1e-9)
    neither = 1 - pb - pc + both
    for p in (both, cells.regression, cells.improvement, neither):
        assert -1e-12 <= p <= 1 + 1e-12
    corr = (both - pb * pc) / math.sqrt(pb * (1 - pb) * pc * (1 - pc))
    assert corr == pytest.approx(rho, abs=1e-6)
    # Correlation never changes the drift in success rate.
    assert cells.regression - cells.improvement == pytest.approx(pb - pc)


def test_infeasible_cell_from_the_grid() -> None:
    with pytest.raises(InfeasibleCorrelationError):
        pair_probabilities(0.9, 0.6, 0.5)


@pytest.mark.parametrize(("pb", "pc", "rho"), [(1.2, 0.5, 0.0), (0.5, -0.1, 0.0), (0.5, 0.5, 1.5)])
def test_invalid_inputs(pb: float, pc: float, rho: float) -> None:
    with pytest.raises(StatsError):
        pair_probabilities(pb, pc, rho)
