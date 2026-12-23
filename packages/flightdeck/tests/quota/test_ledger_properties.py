"""Invariant I8: the quota ledger never lets recorded usage exceed a configured limit.

Successful requests report at most their estimate here: an estimate is
prompt characters / 4 plus max_tokens, which bounds what the provider can
bill. Usage above the estimate is the one case the ledger records but cannot
prevent (see the module docstring); test_ledger.py covers it separately.
"""

from __future__ import annotations

import contextlib
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from flightdeck.contracts.config import Limits
from flightdeck.contracts.errors import QuotaExhaustedError
from flightdeck.contracts.ports import Reservation
from flightdeck.quota import OversizedRequestError, SqliteQuotaLedger

KEY = ("groq", "m1")

reserve_op = st.tuples(st.just("reserve"), st.integers(0, 60))
settle_op = st.tuples(st.sampled_from(["settle_ok", "settle_fail"]), st.integers(0, 100), st.floats(0, 1))
tick_op = st.tuples(st.just("tick"), st.integers(0, 3 * 3600))
operations = st.lists(st.one_of(reserve_op, settle_op, tick_op), max_size=60)
limits_strategy = st.builds(
    Limits,
    requests_per_minute=st.none() | st.integers(1, 6),
    requests_per_day=st.none() | st.integers(1, 30),
    tokens_per_minute=st.none() | st.integers(1, 150),
    tokens_per_day=st.none() | st.integers(1, 600),
)


def _limit_of(limits: Limits, kind: str, field: str) -> int | None:
    per = "minute" if kind == "minute" else "day"
    value: int | None = getattr(limits, f"{field}_per_{per}")
    return value


def _assert_within(conn: sqlite3.Connection, limits: Limits) -> None:
    for kind, requests, tokens in conn.execute("SELECT window_kind, requests, tokens FROM quota_windows"):
        request_limit = _limit_of(limits, kind, "requests")
        token_limit = _limit_of(limits, kind, "tokens")
        assert request_limit is None or requests <= request_limit
        assert token_limit is None or tokens <= token_limit


@settings(max_examples=150, deadline=None)
@given(limits=limits_strategy, ops=operations)
def test_recorded_usage_never_exceeds_a_limit(limits: Limits, ops: list[tuple[object, ...]]) -> None:
    now = [datetime(2026, 12, 19, 23, 50, tzinfo=UTC)]
    with SqliteQuotaLedger(Path(":memory:"), {KEY: limits}, lambda: now[0]) as led:
        _run(led, limits, ops, now)


def _run(led: SqliteQuotaLedger, limits: Limits, ops: list[tuple[object, ...]], now: list[datetime]) -> None:
    open_reservations: list[Reservation] = []
    for op in ops:
        match op:
            case ("reserve", int(estimate)):
                with contextlib.suppress(QuotaExhaustedError, OversizedRequestError):
                    open_reservations.append(led.reserve(*KEY, estimate))
            case ("settle_ok" | "settle_fail" as kind, int(index), float(fraction)) if open_reservations:
                res = open_reservations.pop(index % len(open_reservations))
                used = int(res.estimated_tokens * fraction)
                led.settle(res, used, succeeded=kind == "settle_ok")
            case ("tick", int(seconds)):
                now[0] += timedelta(seconds=seconds)
            case _:
                continue
        _assert_within(led._conn, limits)
