"""Wilson interval against published values and its edge cases."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from flightdeck.stats.errors import StatsError
from flightdeck.stats.intervals import wilson, z_value


def test_z_value_matches_the_normal_quantile() -> None:
    assert z_value(0.95) == pytest.approx(1.959964, abs=1e-6)
    assert z_value(0.90) == pytest.approx(1.644854, abs=1e-6)


@pytest.mark.parametrize(
    ("successes", "trials", "lo", "hi"),
    [
        # Values from Newcombe (1998), table I, method 3, and direct computation.
        (8, 10, 0.4902, 0.9433),
        (0, 10, 0.0, 0.2775),
        (10, 10, 0.7225, 1.0),
        (81, 263, 0.2553, 0.3662),
        (15, 148, 0.0624, 0.1605),
    ],
)
def test_wilson_matches_known_values(successes: int, trials: int, lo: float, hi: float) -> None:
    interval = wilson(successes, trials)
    assert interval.estimate == pytest.approx(successes / trials)
    assert interval.lo == pytest.approx(lo, abs=1e-4)
    assert interval.hi == pytest.approx(hi, abs=1e-4)
    assert interval.level == 0.95


@given(st.integers(1, 500).flatmap(lambda n: st.tuples(st.integers(0, n), st.just(n))))
def test_wilson_is_inside_unit_interval_and_contains_estimate(case: tuple[int, int]) -> None:
    successes, trials = case
    interval = wilson(successes, trials)
    assert 0.0 <= interval.lo <= interval.estimate <= interval.hi <= 1.0


def test_wilson_is_symmetric_under_relabelling() -> None:
    a, b = wilson(3, 8), wilson(5, 8)
    assert a.lo == pytest.approx(1 - b.hi)
    assert a.hi == pytest.approx(1 - b.lo)


@pytest.mark.parametrize(("successes", "trials"), [(0, 0), (-1, 5), (6, 5)])
def test_wilson_rejects_invalid_counts(successes: int, trials: int) -> None:
    with pytest.raises(StatsError):
        wilson(successes, trials)


@pytest.mark.parametrize("level", [0.0, 1.0, 1.5])
def test_invalid_level_is_rejected(level: float) -> None:
    with pytest.raises(StatsError):
        z_value(level)
