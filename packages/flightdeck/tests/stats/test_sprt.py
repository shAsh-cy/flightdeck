"""SPRT: closed forms, exact error rates by enumeration, scalar and array agreement."""

from __future__ import annotations

import math

import numpy as np
import pytest

from flightdeck.stats.decision import TestDecision
from flightdeck.stats.errors import StatsError
from flightdeck.stats.sprt import Sprt, q1_from_effect, worst_case_q1

GATE = Sprt.from_effect(alpha=0.05, beta=0.20, min_effect=0.20)


def test_q1_closed_form_at_a_reference_rate() -> None:
    # 0.8 * 0.4 / (0.8 * 0.4 + 0.2 * 0.6) = 0.32 / 0.44
    assert q1_from_effect(0.8, 0.2) == pytest.approx(8 / 11)


def test_gate_q1_is_the_worst_case_over_baseline_rates() -> None:
    # 1.44 / (1.44 + 0.64) = 9/13, reached at p = (1 + 0.2) / 2 = 0.6.
    assert worst_case_q1(0.2) == pytest.approx(9 / 13)
    assert GATE.q1 == pytest.approx(9 / 13)
    assert q1_from_effect(0.6, 0.2) == pytest.approx(9 / 13)
    for delta in (0.05, 0.1, 0.2, 0.3, 0.5):
        grid = [delta + (1 - delta) * i / 2000 for i in range(1, 2000)]
        assert min(q1_from_effect(p, delta) for p in grid) == pytest.approx(worst_case_q1(delta), abs=1e-6)
        assert all(q1_from_effect(p, delta) >= worst_case_q1(delta) - 1e-12 for p in grid)


@pytest.mark.parametrize("delta", [0.0, 1.0])
def test_worst_case_q1_rejects_invalid_effects(delta: float) -> None:
    with pytest.raises(StatsError):
        worst_case_q1(delta)


def test_q1_matches_the_conditional_probability_of_a_regression() -> None:
    p, delta = 0.6, 0.15
    regression = p * (1 - (p - delta))
    improvement = (1 - p) * (p - delta)
    assert q1_from_effect(p, delta) == pytest.approx(regression / (regression + improvement))


@pytest.mark.parametrize(("p", "delta"), [(0.0, 0.1), (1.0, 0.1), (0.5, 0.0), (0.5, 0.5), (0.5, -0.1)])
def test_q1_rejects_invalid_parameters(p: float, delta: float) -> None:
    with pytest.raises(StatsError):
        q1_from_effect(p, delta)


def test_ville_bounds() -> None:
    # Ville's thresholds: exp(-A) = alpha and exp(B) = beta.
    assert GATE.upper == pytest.approx(math.log(20.0))
    assert GATE.lower == pytest.approx(math.log(0.2))


@pytest.mark.parametrize(
    ("alpha", "beta", "q1"),
    [(0.0, 0.2, 0.7), (0.05, 1.0, 0.7), (0.6, 0.5, 0.7), (0.05, 0.2, 0.5), (0.05, 0.2, 1.0)],
)
def test_invalid_test_parameters(alpha: float, beta: float, q1: float) -> None:
    with pytest.raises(StatsError):
        Sprt(alpha=alpha, beta=beta, q1=q1)


def test_llr_steps() -> None:
    up, down = math.log(18 / 13), math.log(8 / 13)
    state = GATE.state(3, 2)
    assert state.llr == pytest.approx(3 * up + 2 * down)
    assert (state.regressions, state.improvements, state.q1) == (3, 2, GATE.q1)
    assert (state.upper, state.lower) == (GATE.upper, GATE.lower)


def test_decisions_at_the_first_crossing() -> None:
    # log(20)/log(18/13) = 9.2, so 10 straight regressions reject and 9 do not.
    assert GATE.state(9, 0).decision is TestDecision.UNDECIDED
    assert GATE.state(10, 0).decision is TestDecision.REGRESSION
    # log(0.2)/log(8/13) = 3.3, so 4 straight improvements accept H0.
    assert GATE.state(0, 3).decision is TestDecision.UNDECIDED
    assert GATE.state(0, 4).decision is TestDecision.NO_REGRESSION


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


def test_exact_type_one_error_when_stopping_at_either_bound() -> None:
    # Stopping at the first crossing of either bound, exp(-A) = alpha bounds it.
    reject, accept = exact_error_rates(GATE, 0.5, 400)
    assert reject + accept == pytest.approx(1.0, abs=1e-6)
    assert reject <= 0.05


def test_exact_power_at_q1_is_at_least_one_minus_beta() -> None:
    reject, _ = exact_error_rates(GATE, GATE.q1, 400)
    assert reject >= 0.8


@pytest.mark.parametrize("p", [0.3, 0.5, 0.6, 0.7, 0.8, 0.9])
def test_a_drop_of_min_effect_is_accepted_with_probability_at_most_beta_at_any_rate(p: float) -> None:
    # q at any baseline rate is at least the worst case the test is sized for.
    _, accept = exact_error_rates(GATE, q1_from_effect(p, 0.2), 400)
    assert accept <= 0.2


def test_truncation_never_raises_type_one_error() -> None:
    # Truncating can only turn would-be rejections into inconclusive runs.
    rates = [exact_error_rates(GATE, 0.5, n)[0] for n in (5, 10, 20, 40, 400)]
    assert rates == sorted(rates)


def ever_crosses(sprt: Sprt, q: float, max_pairs: int, *, upper: bool) -> float:
    """Exact P(the LLR ever reaches one bound within ``max_pairs`` discordant pairs)
    when the other bound does not stop the walk: the gate's deferred pass keeps
    watching after an acceptance, so this is the event its error bounds must cover."""
    hit = 0.0
    states = {(0, 0): 1.0}
    for _ in range(max_pairs):
        nxt: dict[tuple[int, int], float] = {}
        for (r, i), mass in states.items():
            for state, weight in (((r + 1, i), q), ((r, i + 1), 1 - q)):
                llr = sprt.state(*state).llr
                if (llr >= sprt.upper) if upper else (llr <= sprt.lower):
                    hit += mass * weight
                else:
                    nxt[state] = nxt.get(state, 0.0) + mass * weight
        states = nxt
    return hit


def test_villes_inequality_bounds_rejection_under_continuation() -> None:
    # Continuing past the lower bound cannot push type I error above alpha.
    assert ever_crosses(GATE, 0.5, 150, upper=True) <= 0.05


@pytest.mark.parametrize("p", [0.5, 0.6, 0.8, 0.9])
def test_villes_inequality_bounds_false_acceptance_under_continuation(p: float) -> None:
    # Continuing past the upper bound cannot push P(accept H0 | drop of min_effect) above beta.
    assert ever_crosses(GATE, q1_from_effect(p, 0.2), 150, upper=False) <= 0.2
