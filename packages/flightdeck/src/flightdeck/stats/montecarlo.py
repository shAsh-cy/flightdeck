"""Vectorised simulation of the truncated SPRT, using the gate's own Sprt.

A stream is one gate run: up to ``budget`` paired trials, each concordant,
a regression or an improvement. The budget counts candidate trials, so
concordant pairs spend budget without moving the LLR; the run stops at the
first trial where the LLR crosses a bound, or is inconclusive at the budget.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from flightdeck.stats.correlated import PairProbabilities
from flightdeck.stats.decision import TestDecision
from flightdeck.stats.sprt import Sprt


@dataclass(frozen=True, slots=True)
class StreamCounts:
    """Outcomes of a batch of simulated gate runs. Counts add across batches."""

    streams: int
    rejections: int
    """Streams that crossed the upper bound (decided regression)."""
    acceptances: int
    """Streams that crossed the lower bound (decided no regression)."""
    trials: int
    """Candidate trials used, summed over streams; inconclusive streams used the budget."""

    @property
    def inconclusive(self) -> int:
        return self.streams - self.rejections - self.acceptances

    def __add__(self, other: StreamCounts) -> StreamCounts:
        return StreamCounts(
            streams=self.streams + other.streams,
            rejections=self.rejections + other.rejections,
            acceptances=self.acceptances + other.acceptances,
            trials=self.trials + other.trials,
        )


EMPTY = StreamCounts(streams=0, rejections=0, acceptances=0, trials=0)


def simulate_streams(
    sprt: Sprt, cells: PairProbabilities, *, budget: int, streams: int, rng: np.random.Generator
) -> StreamCounts:
    """Run ``streams`` independent truncated SPRTs of at most ``budget`` trials each."""
    u = rng.random((streams, budget))
    regression = u < cells.regression
    improvement = (u >= cells.regression) & (u < cells.discordance)
    regressions = np.cumsum(regression, axis=1, dtype=np.int32)
    improvements = np.cumsum(improvement, axis=1, dtype=np.int32)
    codes = sprt.codes(sprt.llr(regressions, improvements))
    decided = codes != TestDecision.UNDECIDED
    any_decided = decided.any(axis=1)
    # argmax returns the first True along the row: the trial at which the
    # sequential test stops. Later crossings never happen because it stopped.
    first = decided.argmax(axis=1)
    final = codes[np.arange(streams), first] * any_decided
    used = np.where(any_decided, first + 1, budget)
    return StreamCounts(
        streams=streams,
        rejections=int((final == TestDecision.REGRESSION).sum()),
        acceptances=int((final == TestDecision.NO_REGRESSION).sum()),
        trials=int(used.sum()),
    )
