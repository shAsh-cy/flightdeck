"""pass^k and pass@k: exact unbiasedness, I9 exclusion, bootstrap behaviour."""

from __future__ import annotations

import math
from fractions import Fraction

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from flightdeck.contracts.ports import Estimator
from flightdeck.stats.bootstrap import percentile_interval, resampled_means
from flightdeck.stats.errors import NoEligibleTasksError, StatsError
from flightdeck.stats.passk import (
    TaskCount,
    pass_at_k,
    pass_at_k_estimator,
    pass_at_k_task,
    pass_hat_k,
    pass_hat_k_estimator,
    pass_hat_k_task,
)
from flightdeck.stats.rng import philox


def test_per_task_estimators_match_hand_computed_values() -> None:
    assert pass_hat_k_task(5, 8, 2) == pytest.approx(10 / 28)
    assert pass_at_k_task(5, 8, 2) == pytest.approx(1 - 3 / 28)
    assert pass_hat_k_task(8, 8, 8) == 1.0
    assert pass_hat_k_task(7, 8, 8) == 0.0
    assert pass_at_k_task(0, 8, 3) == 0.0
    assert pass_hat_k_task(3, 8, 1) == pytest.approx(3 / 8)


@pytest.mark.parametrize(
    ("n", "k", "p"), [(5, 3, Fraction(3, 10)), (8, 4, Fraction(9, 10)), (8, 8, Fraction(1, 2))]
)
def test_estimators_are_exactly_unbiased_by_enumeration(n: int, k: int, p: Fraction) -> None:
    # E[C(c,k)/C(n,k)] over c ~ Binomial(n, p) is p^k; checked over every c.
    weights = [math.comb(n, c) * p**c * (1 - p) ** (n - c) for c in range(n + 1)]
    hat = sum(w * Fraction(math.comb(c, k), math.comb(n, k)) for c, w in enumerate(weights))
    assert hat == p**k
    assert float(hat) == pytest.approx(
        sum(float(w) * pass_hat_k_task(c, n, k) for c, w in enumerate(weights))
    )
    at = sum(float(w) * pass_at_k_task(c, n, k) for c, w in enumerate(weights))
    assert at == pytest.approx(float(1 - (1 - p) ** k))


@pytest.mark.parametrize(("passes", "trials", "k"), [(1, 2, 3), (0, 0, 1), (1, 2, 0)])
def test_per_task_rejects_k_out_of_range(passes: int, trials: int, k: int) -> None:
    with pytest.raises(StatsError):
        pass_hat_k_task(passes, trials, k)


def test_task_count_validates() -> None:
    with pytest.raises(StatsError):
        TaskCount(task="t", passes=3, trials=2)


counts_strategy = st.lists(
    st.integers(0, 10).flatmap(lambda n: st.tuples(st.integers(0, n), st.just(n))), min_size=1, max_size=12
)


@settings(max_examples=60, deadline=None)
@given(counts_strategy, st.integers(1, 8))
def test_i9_only_tasks_with_k_trials_are_used_and_the_rest_are_listed(
    raw: list[tuple[int, int]], k: int
) -> None:
    counts = [TaskCount(task=f"t{i}", passes=c, trials=n) for i, (c, n) in enumerate(raw)]
    eligible = [c for c in counts if c.trials >= k]
    expected_excluded = tuple(c.task for c in counts if c.trials < k)
    if not eligible:
        with pytest.raises(NoEligibleTasksError) as info:
            pass_hat_k(counts, k, seed=1, resamples=200)
        assert info.value.excluded == expected_excluded
        return
    result = pass_hat_k(counts, k, seed=1, resamples=200)
    assert result.excluded_tasks == expected_excluded
    assert result.n_tasks == len(eligible)
    assert result.k == k
    mean = sum(pass_hat_k_task(c.passes, c.trials, k) for c in eligible) / len(eligible)
    assert result.estimate == pytest.approx(mean)
    assert 0.0 <= result.lo <= result.hi <= 1.0


def test_pass_at_k_is_never_below_pass_hat_k() -> None:
    counts = [TaskCount(task=f"t{i}", passes=i, trials=8) for i in range(9)]
    for k in range(1, 9):
        assert pass_at_k(counts, k, seed=3).estimate >= pass_hat_k(counts, k, seed=3).estimate


def test_bootstrap_is_deterministic_in_the_seed() -> None:
    counts = [TaskCount(task=f"t{i}", passes=i % 9, trials=8) for i in range(24)]
    a = pass_hat_k(counts, 2, seed=20261219)
    assert a == pass_hat_k(counts, 2, seed=20261219)
    assert a.interval != pass_hat_k(counts, 2, seed=7).interval


def test_identical_tasks_give_a_zero_width_interval() -> None:
    counts = [TaskCount(task=f"t{i}", passes=6, trials=8) for i in range(10)]
    result = pass_hat_k(counts, 2, seed=1)
    assert result.lo == result.hi == pytest.approx(15 / 28)


def test_bootstrap_spread_matches_the_standard_error_of_a_mean() -> None:
    # The bootstrap standard deviation of a mean of T values is sd * sqrt((T-1)/T) / sqrt(T)
    # with sd the population standard deviation; check it within 3 percent.
    values = np.linspace(0.0, 1.0, 40).reshape(-1, 1)
    means = resampled_means(values, 20_000, philox(5, "test"))[:, 0]
    expected = values.std() / math.sqrt(40)
    assert means.std() == pytest.approx(expected, rel=0.03)
    interval = percentile_interval(0.5, means)
    assert interval.hi - interval.lo == pytest.approx(2 * 1.96 * expected, rel=0.05)


def test_estimators_satisfy_the_estimator_port() -> None:
    hat: Estimator = pass_hat_k_estimator(seed=1, resamples=100)
    at: Estimator = pass_at_k_estimator(seed=1, resamples=100)
    counts = [(6, 8), (8, 8), (1, 2)]
    assert hat.estimate(counts, 3).estimate == pytest.approx((20 / 56 + 1.0) / 2)
    assert at.estimate(counts, 1).estimate == pytest.approx((6 / 8 + 1.0 + 0.5) / 3)


def test_k_below_one_is_rejected() -> None:
    with pytest.raises(StatsError):
        pass_hat_k([TaskCount(task="t", passes=1, trials=2)], 0, seed=1)
