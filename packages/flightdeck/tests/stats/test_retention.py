"""Retention: known ratios, pairing, zero clean success."""

from __future__ import annotations

import pytest

from flightdeck.stats.errors import NoEligibleTasksError, StatsError, ZeroCleanSuccessError
from flightdeck.stats.retention import RetentionCount, retention


def _count(task: str, clean: tuple[int, int], fault: tuple[int, int]) -> RetentionCount:
    return RetentionCount(
        task=task, clean_passes=clean[0], clean_trials=clean[1], fault_passes=fault[0], fault_trials=fault[1]
    )


def test_ratio_of_mean_task_rates() -> None:
    counts = [_count("a", (8, 8), (4, 8)), _count("b", (4, 8), (2, 8))]
    result = retention(counts, fault_class="truncate", seed=1, resamples=500)
    # mean fault rate 0.375 over mean clean rate 0.75
    assert result.interval.estimate == pytest.approx(0.5)
    assert result.n_tasks == 2
    assert result.undefined_resamples == 0


def test_paired_bootstrap_has_zero_width_when_fault_equals_clean_per_task() -> None:
    # Pairing makes every resample's ratio exactly 1. Resampling the two rates
    # independently would give a wide interval here.
    counts = [_count(f"t{i}", (i, 8), (i, 8)) for i in range(1, 9)]
    result = retention(counts, fault_class="x", seed=2)
    assert result.interval.lo == pytest.approx(1.0)
    assert result.interval.hi == pytest.approx(1.0)


def test_zero_clean_success_is_an_explicit_error() -> None:
    counts = [_count("a", (0, 8), (3, 8)), _count("b", (0, 4), (0, 4))]
    with pytest.raises(ZeroCleanSuccessError):
        retention(counts, fault_class="x", seed=1)


def test_resamples_with_zero_clean_success_are_counted_not_hidden() -> None:
    counts = [_count("a", (8, 8), (4, 8)), *(_count(f"z{i}", (0, 8), (0, 8)) for i in range(3))]
    result = retention(counts, fault_class="x", seed=4, resamples=2_000)
    # P(task a never drawn in 4 draws) = (3/4)^4, about 0.316 of resamples.
    assert result.undefined_resamples / 2_000 == pytest.approx(0.316, abs=0.03)
    assert result.interval.estimate == pytest.approx(0.5)


def test_tasks_without_both_arms_are_excluded_and_listed() -> None:
    counts = [_count("a", (8, 8), (4, 8)), _count("b", (0, 0), (4, 8)), _count("c", (3, 4), (0, 0))]
    result = retention(counts, fault_class="x", seed=1, resamples=100)
    assert result.excluded_tasks == ("b", "c")
    with pytest.raises(NoEligibleTasksError):
        retention(counts[1:], fault_class="x", seed=1)


def test_invalid_counts_are_rejected() -> None:
    with pytest.raises(StatsError):
        _count("a", (9, 8), (1, 8))
