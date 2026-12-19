"""SPRT: closed forms, exact error rates by enumeration, scalar and array agreement."""

from __future__ import annotations

import math

import numpy as np
import pytest

from flightdeck.stats.decision import TestDecision
from flightdeck.stats.errors import StatsError
from flightdeck.stats.sprt import Sprt, q1_from_effect

GATE = Sprt.from_effect(alpha=0.05, beta=0.20, reference_success=0.80, min_effect=0.20)


def test_q1_closed_form_at_the_gate_parameters() -> None:
    # 0.8 * 0.4 / (0.8 * 0.4 + 0.2 * 0.6) = 0.32 / 0.44
    assert q1_from_effect(0.8, 0.2) == pytest.approx(8 / 11)
    assert GATE.q1 == pytest.approx(8 / 11)


def test_q1_matches_the_conditional_probability_of_a_regression() -> None:
    p, delta = 0.6, 0.15
    regression = p * (1 - (p - delta))
    improvement = (1 - p) * (p - delta)
    assert q1_from_effect(p, delta) == pytest.approx(regression / (regression + improvement))


@pytest.mark.parametrize(("p", "delta"), [(0.0, 0.1), (1.0, 0.1), (0.5, 0.0), (0.5, 0.5), (0.5, -0.1)])
def test_q1_rejects_invalid_parameters(p: float, delta: float) -> None:
    with pytest.raises(StatsError):
        q1_from_effect(p, delta)


def test_wald_bounds() -> None:
    assert GATE.upper == pytest.approx(math.log(16.0))
    assert GATE.lower == pytest.approx(math.log(0.2 / 0.95))


@pytest.mark.parametrize(
    ("alpha", "beta", "q1"),
    [(0.0, 0.2, 0.7), (0.05, 1.0, 0.7), (0.6, 0.5, 0.7), (0.05, 0.2, 0.5), (0.05, 0.2, 1.0)],
)
def test_invalid_test_parameters(alpha: float, beta: float, q1: float) -> None:
    with pytest.raises(StatsError):
        Sprt(alpha=alpha, beta=beta, q1=q1)


def test_llr_steps() -> None:
    up, down = math.log(16 / 11), math.log(6 / 11)
    state = GATE.state(3, 2)
    assert state.llr == pytest.approx(3 * up + 2 * down)
    assert (state.regressions, state.improvements, state.q1) == (3, 2, GATE.q1)
    assert (state.upper, state.lower) == (GATE.upper, GATE.lower)


def test_decisions_at_the_first_crossing() -> None:
    # log(16)/log(16/11) = 7.39, so 8 straight regressions reject and 7 do not.
    assert GATE.state(7, 0).decision is TestDecision.UNDECIDED
    assert GATE.state(8, 0).decision is TestDecision.REGRESSION
    # log(0.2/0.95)/log(6/11) = 2.57, so 3 straight improvements accept H0.
    assert GATE.state(0, 2).decision is TestDecision.UNDECIDED
    assert GATE.state(0, 3).decision is TestDecision.NO_REGRESSION


def test_counts_cannot_be_negative() -> None:
    with pytest.raises(StatsError):
        GATE.state(-1, 0)


def test_array_and_scalar_paths_agree() -> None:
    r = np.arange(0, 12).repeat(12)
    i = np.tile(np.arange(0, 12), 12)
    codes = GATE.codes(GATE.llr(r, i))
    for rr, ii, code in zip(r, i, codes, strict=True):
        assert GATE.state(int(rr), int(ii)).decision == code


def exact_error_rates(sprt: Sprt, q: float, max_pairs: int) -> tuple[float, float]:
    """P(reject), P(accept) of the SPRT truncated at ``max_pairs`` discordant pairs,
    by exact propagation over (regressions, improvements) states."""
    alive = {(0, 0): 1.0}
    reject = accept = 0.0
    for _ in range(max_pairs):
        nxt: dict[tuple[int, int], float] = {}
        for (r, i), mass in alive.items():
            for state, weight in (((r + 1, i), q), ((r, i + 1), 1 - q)):
                decision = sprt.state(*state).decision
                if decision is TestDecision.REGRESSION:
                    reject += mass * weight
                elif decision is TestDecision.NO_REGRESSION:
                    accept += mass * weight
                else:
                    nxt[state] = nxt.get(state, 0.0) + mass * weight
        alive = nxt
    return reject, accept


def test_exact_type_one_error_respects_walds_inequality() -> None:
    # Wald: alpha' <= exp(-A) (1 - beta') <= alpha / (1 - beta) = 0.0625. With
    # overshoot the realised value is below alpha itself for these parameters.
    reject, accept = exact_error_rates(GATE, 0.5, 400)
    assert reject + accept == pytest.approx(1.0, abs=1e-9)
    assert reject <= 0.05 / 0.8
    assert reject <= 0.05


def test_exact_power_at_q1_is_at_least_one_minus_beta() -> None:
    reject, _ = exact_error_rates(GATE, GATE.q1, 400)
    assert reject >= 0.8


def test_truncation_never_raises_type_one_error() -> None:
    # Truncating can only turn would-be rejections into inconclusive runs.
    rates = [exact_error_rates(GATE, 0.5, n)[0] for n in (5, 10, 20, 40, 400)]
    assert rates == sorted(rates)
