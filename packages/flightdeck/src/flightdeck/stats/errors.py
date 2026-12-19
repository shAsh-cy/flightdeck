"""Typed errors of the statistics module.

``flightdeck.stats`` imports nothing from Flightdeck, so these derive from
ValueError rather than from flightdeck.contracts.errors. Callers that need the
Flightdeck hierarchy wrap them at their boundary.
"""

from __future__ import annotations


class StatsError(ValueError):
    """Base class for invalid input to a statistic."""


class NoEligibleTasksError(StatsError):
    """Every task was excluded, so the statistic has no data (I9)."""

    def __init__(self, k: int, excluded: tuple[str, ...]) -> None:
        super().__init__(f"no task has at least {k} completed trials; excluded: {', '.join(excluded)}")
        self.k = k
        self.excluded = excluded


class ZeroCleanSuccessError(StatsError):
    """Retention divides by clean success, which is zero here: the ratio is undefined."""


class UndefinedKappaError(StatsError):
    """Both raters used one and the same label, so chance agreement is 1 and kappa is 0/0."""
