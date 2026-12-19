"""Interval values and the Wilson score interval."""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import NormalDist

from flightdeck.stats.errors import StatsError

LEVEL = 0.95


@dataclass(frozen=True, slots=True)
class Interval:
    """Point estimate with a two-sided interval. Field names match contracts.results.Interval."""

    estimate: float
    lo: float
    hi: float
    level: float = LEVEL


def z_value(level: float) -> float:
    """Two-sided standard normal quantile: 1.959964 for 0.95."""
    if not 0.0 < level < 1.0:
        raise StatsError(f"confidence level must be in (0, 1), got {level}")
    return NormalDist().inv_cdf(0.5 + level / 2.0)


def wilson(successes: int, trials: int, level: float = LEVEL) -> Interval:
    """Wilson score interval for a binomial proportion.

    Chosen over the Wald interval because per-task trial counts are small (n = 8)
    and success rates sit near 0 or 1, where Wald collapses to zero width and
    undercovers. Wilson inverts the score test, so it stays inside [0, 1] and keeps
    close to nominal coverage at small n.
    """
    if trials <= 0:
        raise StatsError("wilson needs at least one trial")
    if not 0 <= successes <= trials:
        raise StatsError(f"successes must be in [0, {trials}], got {successes}")
    z = z_value(level)
    p = successes / trials
    z2n = z * z / trials
    centre = (p + z2n / 2.0) / (1.0 + z2n)
    half = z * math.sqrt(p * (1.0 - p) / trials + z2n / (4.0 * trials)) / (1.0 + z2n)
    # The score interval always contains p in exact arithmetic (the score statistic
    # is zero there); at 0 or n successes cancellation can leave lo a few ulps above
    # 0 or hi below 1, so the bounds are clamped to the estimate.
    lo = min(p, max(0.0, centre - half))
    hi = max(p, min(1.0, centre + half))
    return Interval(estimate=p, lo=lo, hi=hi, level=level)
