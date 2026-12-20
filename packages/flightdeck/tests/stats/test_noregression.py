"""The no-regression SPRT and the combined gate test."""

from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from flightdeck.stats.correlated import InfeasibleCorrelationError, pair_probabilities
from flightdeck.stats.decision import TestDecision
from flightdeck.stats.errors import StatsError
from flightdeck.stats.gatetest import GateTest, defer_pass
from flightdeck.stats.noregression import NoRegressionSprt

TEST = NoRegressionSprt(beta=0.2, min_effect=0.2)
GATE = GateTest.from_effect(alpha=0.05, beta=0.2, min_effect=0.2)


def test_llr_steps_and_threshold() -> None:
    assert TEST.accept_ok == pytest.approx(math.log(5.0))
    state = TEST.state(10, 2)
    assert state.llr == pytest.approx(2 * math.log(0.05 / 0.2) + 8 * math.log(0.95 / 0.8))
    assert (state.pairs, state.regressions, state.accept_ok) == (10, 2, TEST.accept_ok)


def test_an_unchanged_candidate_passes_after_ten_clean_pairs() -> None:
    # log(5) / log(0.95 / 0.8) = 9.37
    assert TEST.state(9, 0).decision is TestDecision.UNDECIDED
    assert TEST.state(10, 0).decision is TestDecision.NO_REGRESSION
    assert GATE.state(0, 0, 10).decision is TestDecision.NO_REGRESSION


def test_it_never_decides_regression() -> None:
    assert TEST.state(400, 400).decision is TestDecision.UNDECIDED


@pytest.mark.parametrize(("pairs", "regressions"), [(3, 4), (3, -1)])
def test_invalid_counts(pairs: int, regressions: int) -> None:
    with pytest.raises(StatsError):
        TEST.state(pairs, regressions)


@pytest.mark.parametrize(("beta", "effect"), [(0.0, 0.2), (0.2, 1.0)])
def test_invalid_parameters(beta: float, effect: float) -> None:
    with pytest.raises(StatsError):
        NoRegressionSprt(beta=beta, min_effect=effect)


def crossing_probability(r: float, horizon: int) -> float:
    """Exact P(the no-regression test accepts within ``horizon`` pairs) at rate r,
    propagating the distribution of the regression count pair by pair."""
    alive = np.array([1.0])
    accepted = 0.0
    for n in range(1, horizon + 1):
        nxt = np.zeros(n + 1)
        nxt[:-1] += alive * (1 - r)
        nxt[1:] += alive * r
        done = TEST.codes(TEST.llr(np.arange(n + 1), np.full(n + 1, n))) == TestDecision.NO_REGRESSION
        accepted += float(nxt[done].sum())
        nxt[done] = 0.0
        alive = nxt
    return accepted


@pytest.mark.parametrize("r", [0.2, 0.25, 0.4])
def test_villes_bound_holds_exactly_for_rates_at_or_above_min_effect(r: float) -> None:
    assert crossing_probability(r, 400) <= 0.2


def test_the_test_has_power_against_small_rates() -> None:
    assert crossing_probability(0.02, 100) > 0.95


@given(st.floats(0.05, 0.95), st.floats(0.0, 0.5), st.floats(0.0, 1.0))
def test_a_drop_implies_a_regression_rate_at_least_as_large(pb: float, drop: float, rho: float) -> None:
    pc = pb - drop
    if pc <= 0.0:
        return
    try:
        cells = pair_probabilities(pb, pc, rho)
    except InfeasibleCorrelationError:
        return
    assert cells.regression >= pb - pc - 1e-12


def test_combined_codes_put_regression_first() -> None:
    # 17 straight regressions reject; 8 straight improvements accept H0 by the
    # discordant test; 10 clean pairs pass by the no-regression test.
    regressions = np.array([17, 0, 0, 17])
    improvements = np.array([0, 8, 0, 0])
    pairs = np.array([17, 8, 10, 17])
    codes = GATE.codes(regressions, improvements, pairs)
    assert codes.tolist() == [1, -1, -1, 1]


def test_scalar_and_array_paths_agree() -> None:
    for r in range(0, 12):
        for i in range(0, 6):
            for n in (r + i, r + i + 5, r + i + 40):
                code = GATE.codes(np.array([r]), np.array([i]), np.array([n]))[0]
                state = GATE.state(r, i, n)
                assert state.decision == code
                assert state.discordant.regressions == r
                assert state.no_regression.pairs == n


def test_defer_pass_only_touches_passes() -> None:
    codes = np.array([1, -1, 0, -1], dtype=np.int8)
    allowed = np.array([False, False, False, True])
    assert defer_pass(codes, allowed).tolist() == [1, 0, 0, -1]
