"""SqliteQuotaLedger: limits, settling, windows and sharing one file."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from flightdeck.contracts.config import Limits
from flightdeck.contracts.errors import ConfigError, QuotaExhaustedError
from flightdeck.contracts.ports import Reservation
from flightdeck.quota import MinuteLimitError, OversizedRequestError, ReservationError, SqliteQuotaLedger

START = datetime(2026, 12, 19, 10, 30, 15, tzinfo=UTC)
KEY = ("groq", "m1")


class FakeClock:
    def __init__(self, now: datetime = START) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


_OPEN: list[SqliteQuotaLedger] = []


@pytest.fixture(autouse=True)
def _close_ledgers() -> Iterator[None]:
    yield
    while _OPEN:
        _OPEN.pop().close()


def ledger(tmp_path: Path, limits: Limits, clock: FakeClock | None = None) -> SqliteQuotaLedger:
    led = SqliteQuotaLedger(tmp_path / "store.sqlite", {KEY: limits}, clock or FakeClock())
    _OPEN.append(led)
    return led


def windows(path: Path) -> dict[tuple[str, str], tuple[int, int]]:
    with closing(sqlite3.connect(path)) as conn:
        rows = conn.execute(
            "SELECT window_kind, window_start, requests, tokens FROM quota_windows"
        ).fetchall()
    return {(kind, start): (requests, tokens) for kind, start, requests, tokens in rows}


def test_reserve_charges_minute_and_day_windows(tmp_path: Path) -> None:
    led = ledger(tmp_path, Limits())
    res = led.reserve("groq", "m1", 100)
    assert res == Reservation(provider="groq", model="m1", estimated_tokens=100, id=res.id)
    assert windows(tmp_path / "store.sqlite") == {
        ("minute", "2026-12-19T10:30:00Z"): (1, 100),
        ("day", "2026-12-19T00:00:00Z"): (1, 100),
    }


@pytest.mark.parametrize(
    ("limits", "first", "second", "message"),
    [
        (Limits(requests_per_minute=1), 1, 1, "requests per minute"),
        (Limits(requests_per_day=1), 1, 1, "requests per day"),
        (Limits(tokens_per_minute=100), 60, 41, "tokens per minute"),
        (Limits(tokens_per_day=100), 60, 41, "tokens per day"),
    ],
)
def test_each_limit_refuses_the_request_that_would_exceed_it(
    tmp_path: Path, limits: Limits, first: int, second: int, message: str
) -> None:
    led = ledger(tmp_path, limits)
    led.reserve(*KEY, first)
    with pytest.raises(QuotaExhaustedError, match=message):
        led.reserve(*KEY, second)
    # The refused request charged nothing.
    assert windows(tmp_path / "store.sqlite")[("day", "2026-12-19T00:00:00Z")] == (1, first)


def test_only_a_minute_limit_says_when_to_try_again(tmp_path: Path) -> None:
    clock = FakeClock()  # 15 s into the minute
    led = ledger(tmp_path, Limits(requests_per_minute=1, requests_per_day=2), clock)
    led.reserve(*KEY, 1)
    with pytest.raises(MinuteLimitError) as minute:
        led.reserve(*KEY, 1)
    assert minute.value.retry_after_s == 45.0
    clock.advance(seconds=minute.value.retry_after_s)
    led.reserve(*KEY, 1)
    # Both limits are used up now: the day is what counts, so there is nothing to wait for.
    with pytest.raises(QuotaExhaustedError, match="requests per day") as day:
        led.reserve(*KEY, 1)
    assert not isinstance(day.value, MinuteLimitError)


@pytest.mark.parametrize(
    ("limits", "per"),
    [(Limits(tokens_per_minute=100), "minute"), (Limits(tokens_per_day=100), "day")],
)
def test_a_request_no_window_can_hold_is_not_a_quota_stop(tmp_path: Path, limits: Limits, per: str) -> None:
    with pytest.raises(OversizedRequestError, match=f"101 tokens is over the limit of 100 tokens per {per}"):
        ledger(tmp_path, limits).reserve(*KEY, 101)


def test_a_request_exactly_at_the_limit_is_allowed(tmp_path: Path) -> None:
    led = ledger(tmp_path, Limits(tokens_per_minute=100, requests_per_minute=2))
    led.reserve(*KEY, 60)
    led.reserve(*KEY, 40)
    with pytest.raises(QuotaExhaustedError):
        led.reserve(*KEY, 0)


def test_unsettled_reservations_count(tmp_path: Path) -> None:
    led = ledger(tmp_path, Limits(tokens_per_minute=100))
    led.reserve(*KEY, 90)
    with pytest.raises(QuotaExhaustedError):
        led.reserve(*KEY, 20)


def test_settle_replaces_the_estimate_with_actual_usage(tmp_path: Path) -> None:
    led = ledger(tmp_path, Limits(tokens_per_minute=100))
    res = led.reserve(*KEY, 90)
    led.settle(res, 30, succeeded=True)
    led.reserve(*KEY, 70)
    assert windows(tmp_path / "store.sqlite")[("minute", "2026-12-19T10:30:00Z")] == (2, 100)


def test_failed_attempts_are_charged_at_least_their_estimate(tmp_path: Path) -> None:
    led = ledger(tmp_path, Limits(tokens_per_minute=100, requests_per_minute=10))
    res = led.reserve(*KEY, 90)
    led.settle(res, 0, succeeded=False)
    with pytest.raises(QuotaExhaustedError, match="tokens per minute"):
        led.reserve(*KEY, 20)
    assert windows(tmp_path / "store.sqlite")[("minute", "2026-12-19T10:30:00Z")] == (1, 90)


def test_failed_attempt_reporting_more_than_the_estimate_is_charged_in_full(tmp_path: Path) -> None:
    led = ledger(tmp_path, Limits())
    led.settle(led.reserve(*KEY, 10), 25, succeeded=False)
    assert windows(tmp_path / "store.sqlite")[("day", "2026-12-19T00:00:00Z")] == (1, 25)


def test_settling_twice_charges_once(tmp_path: Path) -> None:
    led = ledger(tmp_path, Limits())
    res = led.reserve(*KEY, 50)
    led.settle(res, 10, succeeded=True)
    led.settle(res, 10, succeeded=True)
    assert windows(tmp_path / "store.sqlite")[("day", "2026-12-19T00:00:00Z")] == (1, 10)


def test_settle_rejects_unknown_reservations_and_negative_usage(tmp_path: Path) -> None:
    led = ledger(tmp_path, Limits())
    with pytest.raises(ReservationError, match="unknown"):
        led.settle(Reservation(provider="groq", model="m1", estimated_tokens=1, id=999), 1, succeeded=True)
    res = led.reserve(*KEY, 5)
    with pytest.raises(ReservationError):
        led.settle(res, -1, succeeded=True)
    with pytest.raises(ReservationError):
        led.reserve(*KEY, -1)


def test_minute_limits_reset_in_the_next_minute_but_day_limits_do_not(tmp_path: Path) -> None:
    clock = FakeClock()
    led = ledger(tmp_path, Limits(requests_per_minute=1, requests_per_day=2), clock)
    led.reserve(*KEY, 1)
    with pytest.raises(QuotaExhaustedError):
        led.reserve(*KEY, 1)
    clock.advance(seconds=45)
    led.reserve(*KEY, 1)
    clock.advance(minutes=1)
    with pytest.raises(QuotaExhaustedError, match="requests per day"):
        led.reserve(*KEY, 1)


def test_day_windows_are_utc_days(tmp_path: Path) -> None:
    clock = FakeClock(datetime(2026, 12, 19, 23, 59, 30, tzinfo=UTC))
    led = ledger(tmp_path, Limits(requests_per_day=1), clock)
    led.reserve(*KEY, 1)
    # 01:30 on the 20th in UTC+2 is still 23:30 UTC on the 19th.
    clock.now = datetime(2026, 12, 20, 1, 30, tzinfo=timezone(timedelta(hours=2)))
    with pytest.raises(QuotaExhaustedError):
        led.reserve(*KEY, 1)
    clock.now = datetime(2026, 12, 20, 2, 30, tzinfo=timezone(timedelta(hours=2)))
    led.reserve(*KEY, 1)
    assert ("day", "2026-12-20T00:00:00Z") in windows(tmp_path / "store.sqlite")


def test_settle_after_rollover_corrects_the_original_windows(tmp_path: Path) -> None:
    clock = FakeClock()
    led = ledger(tmp_path, Limits(), clock)
    res = led.reserve(*KEY, 100)
    clock.advance(minutes=2)
    led.settle(res, 40, succeeded=True)
    assert windows(tmp_path / "store.sqlite") == {
        ("minute", "2026-12-19T10:30:00Z"): (1, 40),
        ("day", "2026-12-19T00:00:00Z"): (1, 40),
    }


def test_old_minute_windows_are_pruned_and_late_settles_do_not_recreate_them(tmp_path: Path) -> None:
    clock = FakeClock()
    led = ledger(tmp_path, Limits(), clock)
    res = led.reserve(*KEY, 100)
    led.settle(led.reserve(*KEY, 10), 10, succeeded=True)
    clock.advance(days=1)
    led.reserve(*KEY, 1)
    led.settle(res, 50, succeeded=True)
    assert windows(tmp_path / "store.sqlite") == {
        ("day", "2026-12-19T00:00:00Z"): (2, 60),
        ("minute", "2026-12-20T10:30:00Z"): (1, 1),
        ("day", "2026-12-20T00:00:00Z"): (1, 1),
    }
    with closing(sqlite3.connect(tmp_path / "store.sqlite")) as conn:
        # The settled reservation from the earlier day was pruned; the late one and today's remain.
        assert conn.execute("SELECT COUNT(*) FROM quota_reservations").fetchone() == (2,)


def test_pairs_without_limits_are_recorded_but_never_refused(tmp_path: Path) -> None:
    led = ledger(tmp_path, Limits(requests_per_minute=1))
    for _ in range(5):
        led.reserve("other", "m1", 10_000)
    assert windows(tmp_path / "store.sqlite")[("day", "2026-12-19T00:00:00Z")] == (5, 50_000)


def test_naive_clock_is_a_configuration_error(tmp_path: Path) -> None:
    with (
        SqliteQuotaLedger(tmp_path / "q.sqlite", {}, lambda: datetime(2026, 1, 1)) as led,
        pytest.raises(ConfigError, match="timezone-aware"),
    ):
        led.reserve(*KEY, 1)


def test_two_ledgers_on_one_file_share_the_limits(tmp_path: Path) -> None:
    first = ledger(tmp_path, Limits(requests_per_minute=2))
    second = ledger(tmp_path, Limits(requests_per_minute=2))
    first.reserve(*KEY, 1)
    second.reserve(*KEY, 1)
    with pytest.raises(QuotaExhaustedError):
        first.reserve(*KEY, 1)


def test_concurrent_writers_never_overshoot(tmp_path: Path) -> None:
    limit = 25
    granted: list[int] = []
    refused: list[int] = []
    lock = threading.Lock()

    def worker() -> None:
        led = SqliteQuotaLedger(tmp_path / "store.sqlite", {KEY: Limits(requests_per_day=limit)}, FakeClock())
        for _ in range(10):
            try:
                led.reserve(*KEY, 1)
            except QuotaExhaustedError:
                with lock:
                    refused.append(1)
            else:
                with lock:
                    granted.append(1)
        led.close()

    ledger(tmp_path, Limits())  # create the schema once, before the race
    threads = [threading.Thread(target=worker) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(granted) == limit
    assert len(refused) == 60 - limit
    assert windows(tmp_path / "store.sqlite")[("day", "2026-12-19T00:00:00Z")] == (limit, limit)


def test_usage_above_the_estimate_is_recorded_and_blocks_further_requests(tmp_path: Path) -> None:
    led = ledger(tmp_path, Limits(tokens_per_minute=100))
    led.settle(led.reserve(*KEY, 50), 120, succeeded=True)
    assert windows(tmp_path / "store.sqlite")[("minute", "2026-12-19T10:30:00Z")] == (1, 120)
    with pytest.raises(QuotaExhaustedError):
        led.reserve(*KEY, 0)
