"""pass^k and pass@k with task-level bootstrap intervals.

pass^k is the probability that k independent trials of a task all succeed,
averaged over tasks. For a task with c successes in n trials, C(c, k) / C(n, k)
is the unbiased estimator of p^k (it is the probability that k trials drawn
without replacement from the n are all successes, and its expectation over the
binomial is exactly p^k). The plug-in (c / n)^k is biased upward by Jensen's
inequality. pass@k = 1 - C(n - c, k) / C(n, k) is the analogous estimator of
1 - (1 - p)^k, reported for contrast: it rewards one lucky success in k.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from flightdeck.stats.bootstrap import RESAMPLES, percentile_interval, resampled_means
from flightdeck.stats.errors import NoEligibleTasksError, StatsError
from flightdeck.stats.intervals import Interval
from flightdeck.stats.rng import philox


@dataclass(frozen=True, slots=True)
class TaskCount:
    """Completed trials of one task. Errored trials are excluded before this point (I5)."""

    task: str
    passes: int
    trials: int

    def __post_init__(self) -> None:
        if self.trials < 0 or not 0 <= self.passes <= self.trials:
            raise StatsError(f"{self.task}: need 0 <= passes <= trials, got {self.passes}/{self.trials}")


@dataclass(frozen=True, slots=True)
class KEstimate:
    """A pass^k or pass@k estimate. Field names match contracts.results.KPoint; the
    estimate, lo and hi properties make it an IntervalLike as well."""

    k: int
    interval: Interval
    n_tasks: int
    excluded_tasks: tuple[str, ...]

    @property
    def estimate(self) -> float:
        return self.interval.estimate

    @property
    def lo(self) -> float:
        return self.interval.lo

    @property
    def hi(self) -> float:
        return self.interval.hi


type PerTask = Callable[[int, int, int], float]

LABEL_HAT_K = "pass^k"
LABEL_AT_K = "pass@k"


def pass_hat_k_task(passes: int, trials: int, k: int) -> float:
    """Unbiased estimator of p^k for one task: C(c, k) / C(n, k)."""
    _check_k(trials, k)
    return math.comb(passes, k) / math.comb(trials, k)


def pass_at_k_task(passes: int, trials: int, k: int) -> float:
    """Unbiased estimator of 1 - (1 - p)^k for one task: 1 - C(n - c, k) / C(n, k)."""
    _check_k(trials, k)
    return 1.0 - math.comb(trials - passes, k) / math.comb(trials, k)


def pass_hat_k(counts: Sequence[TaskCount], k: int, *, seed: int, resamples: int = RESAMPLES) -> KEstimate:
    """pass^k averaged over tasks with at least k trials, with a bootstrap interval."""
    return _over_tasks(counts, k, pass_hat_k_task, seed=seed, resamples=resamples, purpose=LABEL_HAT_K)


def pass_at_k(counts: Sequence[TaskCount], k: int, *, seed: int, resamples: int = RESAMPLES) -> KEstimate:
    """pass@k averaged over tasks with at least k trials, with a bootstrap interval."""
    return _over_tasks(counts, k, pass_at_k_task, seed=seed, resamples=resamples, purpose=LABEL_AT_K)


@dataclass(frozen=True, slots=True)
class CountsEstimator:
    """contracts.ports.Estimator over anonymous (passes, trials) counts."""

    per_task: PerTask
    purpose: str
    seed: int
    resamples: int = RESAMPLES

    def estimate(self, counts: Sequence[tuple[int, int]], k: int) -> KEstimate:
        named = [TaskCount(task=f"task-{i}", passes=c, trials=n) for i, (c, n) in enumerate(counts)]
        return _over_tasks(
            named, k, self.per_task, seed=self.seed, resamples=self.resamples, purpose=self.purpose
        )


def pass_hat_k_estimator(seed: int, resamples: int = RESAMPLES) -> CountsEstimator:
    return CountsEstimator(per_task=pass_hat_k_task, purpose=LABEL_HAT_K, seed=seed, resamples=resamples)


def pass_at_k_estimator(seed: int, resamples: int = RESAMPLES) -> CountsEstimator:
    return CountsEstimator(per_task=pass_at_k_task, purpose=LABEL_AT_K, seed=seed, resamples=resamples)


def _check_k(trials: int, k: int) -> None:
    if k < 1 or trials < k:
        raise StatsError(f"need 1 <= k <= trials, got k={k}, trials={trials}")


def _over_tasks(
    counts: Sequence[TaskCount], k: int, per_task: PerTask, *, seed: int, resamples: int, purpose: str
) -> KEstimate:
    if k < 1:
        raise StatsError(f"k must be at least 1, got {k}")
    # I9: a task with fewer than k completed trials has no unbiased estimate of
    # p^k at all, so it is left out and named rather than padded.
    eligible = [c for c in counts if c.trials >= k]
    excluded = tuple(c.task for c in counts if c.trials < k)
    if not eligible:
        raise NoEligibleTasksError(k, excluded)
    values = np.array([[per_task(c.passes, c.trials, k)] for c in eligible], dtype=np.float64)
    point = float(values.mean())
    samples = resampled_means(values, resamples, philox(seed, "bootstrap", purpose, k))[:, 0]
    return KEstimate(
        k=k,
        interval=percentile_interval(point, samples),
        n_tasks=len(eligible),
        excluded_tasks=excluded,
    )
