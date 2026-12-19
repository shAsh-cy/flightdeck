"""The vectorised simulation against exact enumeration of the same test."""

from __future__ import annotations

import math

import pytest

from flightdeck.stats.correlated import PairProbabilities
from flightdeck.stats.decision import TestDecision
from flightdeck.stats.montecarlo import simulate_streams
from flightdeck.stats.rng import philox
from flightdeck.stats.sprt import Sprt

GATE = Sprt.from_effect(alpha=0.05, beta=0.20, reference_success=0.80, min_effect=0.20)


def exact_truncated(sprt: Sprt, cells: PairProbabilities, budget: int) -> tuple[float, float, float]:
    """Exact P(reject), P(accept) and expected trials for the trial-level truncated test."""
    concordant = 1.0 - cells.discordance
    alive = {(0, 0): 1.0}
    reject = accept = trials = 0.0
    for t in range(1, budget + 1):
        nxt: dict[tuple[int, int], float] = {}
        for (r, i), mass in alive.items():
            nxt[(r, i)] = nxt.get((r, i), 0.0) + mass * concordant
            for state, weight in (((r + 1, i), cells.regression), ((r, i + 1), cells.improvement)):
                decision = sprt.state(*state).decision
                if decision is TestDecision.REGRESSION:
                    reject += mass * weight
                    trials += mass * weight * t
                elif decision is TestDecision.NO_REGRESSION:
                    accept += mass * weight
                    trials += mass * weight * t
                else:
                    nxt[state] = nxt.get(state, 0.0) + mass * weight
        alive = nxt
    trials += sum(alive.values()) * budget
    return reject, accept, trials


@pytest.mark.parametrize(
    "cells",
    [PairProbabilities(regression=0.1, improvement=0.1), PairProbabilities(regression=0.2, improvement=0.08)],
)
def test_simulation_matches_exact_enumeration(cells: PairProbabilities) -> None:
    budget, streams = 40, 40_000
    reject, accept, trials = exact_truncated(GATE, cells, budget)
    sim = simulate_streams(GATE, cells, budget=budget, streams=streams, rng=philox(1, "mc-test"))
    for observed, expected in ((sim.rejections, reject), (sim.acceptances, accept)):
        se = math.sqrt(expected * (1 - expected) / streams)
        assert observed / streams == pytest.approx(expected, abs=4.5 * se + 1e-9)
    assert sim.trials / streams == pytest.approx(trials, rel=0.02)
    assert sim.inconclusive == streams - sim.rejections - sim.acceptances


def test_no_discordance_means_every_stream_is_inconclusive_at_the_budget() -> None:
    sim = simulate_streams(
        GATE, PairProbabilities(regression=0.0, improvement=0.0), budget=50, streams=100, rng=philox(1)
    )
    assert (sim.rejections, sim.acceptances, sim.inconclusive, sim.trials) == (0, 0, 100, 5000)


def test_simulation_is_deterministic_in_its_generator() -> None:
    cells = PairProbabilities(regression=0.2, improvement=0.2)
    a = simulate_streams(GATE, cells, budget=100, streams=500, rng=philox(9, "x"))
    b = simulate_streams(GATE, cells, budget=100, streams=500, rng=philox(9, "x"))
    c = simulate_streams(GATE, cells, budget=100, streams=500, rng=philox(9, "y"))
    assert a == b
    assert a != c
