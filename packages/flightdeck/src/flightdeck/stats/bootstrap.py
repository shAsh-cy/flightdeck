"""Task-level bootstrap shared by pass^k, pass@k and retention.

The unit of resampling is the task, not the trial: trials of one task share the
task's difficulty and are correlated, so resampling trials would understate the
variance of a mean over tasks.
"""

from __future__ import annotations

import numpy as np
import numpy.typing as npt

from flightdeck.stats.intervals import LEVEL, Interval

RESAMPLES = 10_000

type FloatArray = npt.NDArray[np.float64]


def resampled_means(values: FloatArray, resamples: int, rng: np.random.Generator) -> FloatArray:
    """Column means of ``values`` (tasks by statistics) over task resamples.

    Every column of one resample uses the same task indices, so a ratio of two
    columns (retention) is a paired bootstrap. Returns shape (resamples, columns).
    """
    tasks = values.shape[0]
    index = rng.integers(0, tasks, size=(resamples, tasks))
    means: FloatArray = values[index].mean(axis=1)
    return means


def percentile_interval(point: float, samples: FloatArray, level: float = LEVEL) -> Interval:
    """Percentile bootstrap interval around ``point``."""
    tail = (1.0 - level) / 2.0
    lo, hi = np.quantile(samples, [tail, 1.0 - tail])
    return Interval(estimate=point, lo=float(lo), hi=float(hi), level=level)
