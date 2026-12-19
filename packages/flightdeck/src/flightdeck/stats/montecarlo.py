"""Vectorised simulation of the gate's truncated sequential decision, using the
gate's own GateTest (the discordant-pair SPRT and the no-regression test).

A stream is one gate run: up to ``budget`` paired trials, each concordant,
a regression or an improvement. The budget counts candidate trials, so
concordant pairs spend budget without moving the discordant-pair LLR (they do
move the no-regression test). The run stops at the first trial where the
combined test decides, or is inconclusive at the budget.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from flightdeck.stats.correlated import PairProbabilities
from flightdeck.stats.decision import TestDecision
from flightdeck.stats.gatetest import GateTest, defer_pass


@dataclass(frozen=True, slots=True)
class StreamCounts:
    """Outcomes of a batch of simulated gate runs. Counts add across batches."""

    streams: int
    rejections: int
    """Streams that crossed the upper bound (decided regression)."""
    acceptances: int
    """Streams that decided pass, by either test."""
    trials: int
    """Candidate trials used, summed over streams; inconclusive streams used the budget."""
    pass_trials: int = 0
    """Candidate trials used by the streams that passed, summed."""

    @property
    def inconclusive(self) -> int:
        return self.streams - self.rejections - self.acceptances

    def __add__(self, other: StreamCounts) -> StreamCounts:
        return StreamCounts(
            streams=self.streams + other.streams,
            rejections=self.rejections + other.rejections,
            acceptances=self.acceptances + other.acceptances,
            trials=self.trials + other.trials,
            pass_trials=self.pass_trials + other.pass_trials,
        )


EMPTY = StreamCounts(streams=0, rejections=0, acceptances=0, trials=0)


def simulate_streams(
    test: GateTest,
    cells: PairProbabilities,
    *,
    budget: int,
    streams: int,
    rng: np.random.Generator,
    min_pairs_before_pass: int = 0,
) -> StreamCounts:
    """Run ``streams`` independent gate runs of at most ``budget`` trials each.

    A pass is deferred until ``min_pairs_before_pass`` pairs, as the gate defers it
    until one full round of strata (pairs here are exchangeable, so only the count
    matters)."""
    u = rng.random((streams, budget))
    regression = u < cells.regression
    improvement = (u >= cells.regression) & (u < cells.discordance)
    regressions = np.cumsum(regression, axis=1, dtype=np.int32)
    improvements = np.cumsum(improvement, axis=1, dtype=np.int32)
    pairs = np.arange(1, budget + 1, dtype=np.int32)[np.newaxis, :]
    codes = defer_pass(test.codes(regressions, improvements, pairs), pairs >= min_pairs_before_pass)
    decided = codes != TestDecision.UNDECIDED
    any_decided = decided.any(axis=1)
    # argmax returns the first True along the row: the trial at which the
    # sequential test stops. Later crossings never happen because it stopped.
    first = decided.argmax(axis=1)
    final = codes[np.arange(streams), first] * any_decided
    used = np.where(any_decided, first + 1, budget)
    passed = final == TestDecision.NO_REGRESSION
    return StreamCounts(
        streams=streams,
        rejections=int((final == TestDecision.REGRESSION).sum()),
        acceptances=int(passed.sum()),
        trials=int(used.sum()),
        pass_trials=int(used[passed].sum()),
    )
