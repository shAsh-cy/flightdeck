"""Robustness retention: success under a fault class divided by clean success.

Both rates are means of per-task success rates, so every task weighs the same
whatever its trial count, as in pass^k. The interval is a paired task-level
bootstrap: each resample draws one set of tasks and uses it for the numerator
and the denominator, which keeps the positive correlation between a task's clean
and faulted success (easy tasks are easy in both) and gives a narrower, correct
interval than resampling the two rates independently.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from flightdeck.stats.bootstrap import RESAMPLES, percentile_interval, resampled_means
from flightdeck.stats.errors import NoEligibleTasksError, StatsError, ZeroCleanSuccessError
from flightdeck.stats.intervals import Interval
from flightdeck.stats.rng import philox


@dataclass(frozen=True, slots=True)
class RetentionCount:
    """Completed trials of one task without faults and under one fault class."""

    task: str
    clean_passes: int
    clean_trials: int
    fault_passes: int
    fault_trials: int

    def __post_init__(self) -> None:
        for passes, trials in (
            (self.clean_passes, self.clean_trials),
            (self.fault_passes, self.fault_trials),
        ):
            if trials < 0 or not 0 <= passes <= trials:
                raise StatsError(f"{self.task}: need 0 <= passes <= trials, got {passes}/{trials}")


@dataclass(frozen=True, slots=True)
class RetentionEstimate:
    interval: Interval
    n_tasks: int
    excluded_tasks: tuple[str, ...]
    """Tasks without at least one completed clean and one completed faulted trial."""
    undefined_resamples: int
    """Resamples whose clean success was zero. They have no ratio and are left out of
    the percentiles; a large count means the interval should not be trusted."""


def retention(
    counts: Sequence[RetentionCount], *, fault_class: str, seed: int, resamples: int = RESAMPLES
) -> RetentionEstimate:
    """Retention with a paired task-level bootstrap interval.

    Raises ZeroCleanSuccessError when clean success is zero: the ratio is then
    undefined (or infinite), and reporting any number would be invented.
    """
    eligible = [c for c in counts if c.clean_trials > 0 and c.fault_trials > 0]
    excluded = tuple(c.task for c in counts if c.clean_trials == 0 or c.fault_trials == 0)
    if not eligible:
        raise NoEligibleTasksError(1, excluded)
    rates = np.array(
        [[c.fault_passes / c.fault_trials, c.clean_passes / c.clean_trials] for c in eligible],
        dtype=np.float64,
    )
    fault_mean, clean_mean = rates.mean(axis=0)
    if clean_mean == 0.0:
        raise ZeroCleanSuccessError(f"{fault_class}: clean success is 0, retention is undefined")
    means = resampled_means(rates, resamples, philox(seed, "bootstrap", "retention", fault_class))
    defined = means[:, 1] > 0.0
    ratios = means[defined, 0] / means[defined, 1]
    return RetentionEstimate(
        interval=percentile_interval(float(fault_mean / clean_mean), ratios),
        n_tasks=len(eligible),
        excluded_tasks=excluded,
        undefined_resamples=int(resamples - defined.sum()),
    )
