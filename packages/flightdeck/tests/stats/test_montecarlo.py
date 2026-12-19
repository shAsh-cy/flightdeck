"""The vectorised simulation against exact enumeration of the same test."""

from __future__ import annotations

import math

import numpy as np
import pytest

from flightdeck.stats.correlated import PairProbabilities
from flightdeck.stats.decision import TestDecision
from flightdeck.stats.gatetest import GateTest, defer_pass
from flightdeck.stats.montecarlo import simulate_streams
from flightdeck.stats.rng import philox

GATE = GateTest.from_effect(alpha=0.05, beta=0.20, min_effect=0.20)


def exact_truncated(
    test: GateTest, cells: PairProbabilities, budget: int, floor: int = 0
) -> tuple[float, float, float]:
    """Exact P(reject), P(pass) and expected trials for the trial-level truncated test
    with passes deferred until ``floor`` pairs, by propagating probability over the
    (regressions, improvements) lattice trial by trial."""
    concordant = 1.0 - cells.discordance
    size = budget + 1
    regressions, improvements = np.meshgrid(np.arange(size), np.arange(size), indexing="ij")
    alive = np.zeros((size, size))
    alive[0, 0] = 1.0
    reject = accept = trials = 0.0
    for t in range(1, budget + 1):
        nxt = alive * concordant
        nxt[1:, :] += alive[:-1, :] * cells.regression
        nxt[:, 1:] += alive[:, :-1] * cells.improvement
        codes = defer_pass(
            test.codes(regressions, improvements, np.full_like(regressions, t)),
            np.full(regressions.shape, t >= floor),
        )
        rejected = float(nxt[codes == TestDecision.REGRESSION].sum())
        passed = float(nxt[codes == TestDecision.NO_REGRESSION].sum())
        reject, accept, trials = reject + rejected, accept + passed, trials + t * (rejected + passed)
        nxt[codes != TestDecision.UNDECIDED] = 0.0
        alive = nxt
    return reject, accept, trials + float(alive.sum()) * budget


@pytest.mark.parametrize("floor", [0, 20])
@pytest.mark.parametrize(
    "cells",
    [
        PairProbabilities(regression=0.1, improvement=0.1),
        PairProbabilities(regression=0.2, improvement=0.08),
        PairProbabilities(regression=0.03, improvement=0.01),
    ],
)
def test_simulation_matches_exact_enumeration(cells: PairProbabilities, floor: int) -> None:
    budget, streams = 40, 40_000
    reject, accept, trials = exact_truncated(GATE, cells, budget, floor)
    assert accept > 0.05
    sim = simulate_streams(
        GATE,
        cells,
        budget=budget,
        streams=streams,
        rng=philox(1, "mc-test"),
        min_pairs_before_pass=floor,
    )
    for observed, expected in ((sim.rejections, reject), (sim.acceptances, accept)):
        se = math.sqrt(expected * (1 - expected) / streams)
        assert observed / streams == pytest.approx(expected, abs=4.5 * se + 1e-9)
    assert sim.trials / streams == pytest.approx(trials, rel=0.02)
    assert sim.pass_trials <= sim.trials
    assert sim.inconclusive == streams - sim.rejections - sim.acceptances


def test_no_discordance_passes_every_stream_after_ten_trials() -> None:
    sim = simulate_streams(
        GATE, PairProbabilities(regression=0.0, improvement=0.0), budget=50, streams=100, rng=philox(1)
    )
    assert (sim.rejections, sim.acceptances, sim.inconclusive, sim.trials, sim.pass_trials) == (
        0,
        100,
        0,
        1000,
        1000,
    )


def test_a_pass_waits_for_the_minimum_number_of_pairs() -> None:
    sim = simulate_streams(
        GATE,
        PairProbabilities(regression=0.0, improvement=0.0),
        budget=60,
        streams=100,
        rng=philox(1),
        min_pairs_before_pass=48,
    )
    assert (sim.acceptances, sim.pass_trials) == (100, 4800)
    short = simulate_streams(
        GATE,
        PairProbabilities(regression=0.0, improvement=0.0),
        budget=47,
        streams=100,
        rng=philox(1),
        min_pairs_before_pass=48,
    )
    assert (short.acceptances, short.inconclusive) == (0, 100)


def test_a_budget_too_short_for_any_decision_is_inconclusive() -> None:
    sim = simulate_streams(
        GATE, PairProbabilities(regression=0.0, improvement=0.0), budget=5, streams=100, rng=philox(1)
    )
    assert (sim.acceptances, sim.inconclusive, sim.trials) == (0, 100, 500)


def test_simulation_is_deterministic_in_its_generator() -> None:
    cells = PairProbabilities(regression=0.2, improvement=0.2)
    a = simulate_streams(GATE, cells, budget=100, streams=500, rng=philox(9, "x"))
    b = simulate_streams(GATE, cells, budget=100, streams=500, rng=philox(9, "x"))
    c = simulate_streams(GATE, cells, budget=100, streams=500, rng=philox(9, "y"))
    assert a == b
    assert a != c
