"""SQLite quota ledger for hosted model providers (invariant I8).

Every reservation is charged to its minute and UTC-day windows immediately, at
its estimated size, so unsettled requests and failed attempts count against the
limits. Settling replaces the estimate with what the request really cost.

Reservations run inside ``BEGIN IMMEDIATE`` transactions: SQLite then takes the
write lock before the usage is read, so two processes sharing the ledger file
cannot both see the same headroom and overshoot a limit together.

What the ledger cannot prevent: a successful request that used more tokens than
its estimate. That overshoot is recorded truthfully, and it blocks further
reservations until the window rolls over.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Final

from flightdeck.contracts.config import Limits
from flightdeck.contracts.errors import ConfigError, FlightdeckError, InfrastructureError, QuotaExhaustedError
from flightdeck.contracts.ports import Reservation

__all__ = ["MinuteLimitError", "OversizedRequestError", "ReservationError", "SqliteQuotaLedger"]

_NO_LIMITS: Final = Limits()
_BUSY_TIMEOUT_S: Final = 30.0


class ReservationError(FlightdeckError):
    """A reservation was settled that the ledger does not know, or with a negative cost."""


class OversizedRequestError(InfrastructureError):
    """One request is larger than a whole window, so neither waiting nor resuming the run
    can help. The trial is ``errored`` (I5) and the run goes on."""


class MinuteLimitError(QuotaExhaustedError):
    """A per-minute limit was reached; the next window opens in ``retry_after_s``."""

    def __init__(self, message: str, retry_after_s: float) -> None:
        super().__init__(message)
        self.retry_after_s = retry_after_s


@dataclass(frozen=True, slots=True)
class _Windows:
    minute: str
    day: str
    next_minute_s: float
    """Seconds until the next minute window opens."""


@dataclass(frozen=True, slots=True)
class _Usage:
    requests: int
    tokens: int


def _windows(now: datetime) -> _Windows:
    if now.tzinfo is None:
        raise ConfigError("the quota clock must return timezone-aware datetimes")
    utc = now.astimezone(UTC)
    return _Windows(
        minute=utc.strftime("%Y-%m-%dT%H:%M:00Z"),
        day=utc.strftime("%Y-%m-%dT00:00:00Z"),
        next_minute_s=60.0 - utc.second - utc.microsecond / 1e6,
    )


def _ddl() -> str:
    return resources.files("flightdeck.contracts").joinpath("runstore.sql").read_text(encoding="utf-8")


def _check(name: str, limits: Limits, windows: _Windows, minute: _Usage, day: _Usage, tokens: int) -> None:
    """Refuse a reservation that would exceed a limit: the daily limits first, since
    waiting for the next minute cannot help a day that is used up."""
    _check_size(name, limits, tokens)
    for what, limit, would_be in (
        ("requests per day", limits.requests_per_day, day.requests + 1),
        ("tokens per day", limits.tokens_per_day, day.tokens + tokens),
    ):
        if limit is not None and would_be > limit:
            raise QuotaExhaustedError(f"{name}: the {what} limit of {limit} would be exceeded")
    for what, limit, would_be in (
        ("requests per minute", limits.requests_per_minute, minute.requests + 1),
        ("tokens per minute", limits.tokens_per_minute, minute.tokens + tokens),
    ):
        if limit is not None and would_be > limit:
            message = f"{name}: the {what} limit of {limit} would be exceeded"
            raise MinuteLimitError(message, windows.next_minute_s)


def _check_size(name: str, limits: Limits, tokens: int) -> None:
    for what, limit in (("minute", limits.tokens_per_minute), ("day", limits.tokens_per_day)):
        if limit is not None and tokens > limit:
            raise OversizedRequestError(
                f"{name}: one request of about {tokens} tokens is over the limit of {limit} tokens per {what}"
            )


class SqliteQuotaLedger:
    """Implements flightdeck.contracts.ports.QuotaLedger on the run store's quota tables.

    ``limits`` maps (provider, model) to its configured limits; pairs without an
    entry are recorded but never refused. ``now`` is the only wall-clock read in
    Flightdeck and is injected so tests control it.
    """

    __slots__ = ("_conn", "_limits", "_now")

    def __init__(
        self, path: Path, limits: Mapping[tuple[str, str], Limits], now: Callable[[], datetime]
    ) -> None:
        self._limits = dict(limits)
        self._now = now
        # Autocommit mode: transactions are opened explicitly with BEGIN IMMEDIATE.
        self._conn = sqlite3.connect(path, isolation_level=None, timeout=_BUSY_TIMEOUT_S)
        self._conn.executescript(_ddl())
        # In WAL mode NORMAL never corrupts the file; a power loss can drop the last
        # few commits, which only forgets recent usage on a laptop that just lost
        # power. FULL costs an fsync per request (about 10 ms here).
        self._conn.execute("PRAGMA synchronous = NORMAL")

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> SqliteQuotaLedger:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def reserve(self, provider: str, model: str, estimated_tokens: int) -> Reservation:
        if estimated_tokens < 0:
            raise ReservationError("estimated_tokens must be >= 0")
        windows = _windows(self._now())
        limits = self._limits.get((provider, model), _NO_LIMITS)
        with self._immediate() as conn:
            self._prune(conn, windows)
            minute = self._usage(conn, provider, model, "minute", windows.minute)
            day = self._usage(conn, provider, model, "day", windows.day)
            _check(f"{provider}/{model}", limits, windows, minute, day, estimated_tokens)
            self._charge(conn, provider, model, windows, estimated_tokens)
            cursor = conn.execute(
                "INSERT INTO quota_reservations (provider, model, estimated_tokens, minute_start, day_start)"
                " VALUES (?, ?, ?, ?, ?)",
                (provider, model, estimated_tokens, windows.minute, windows.day),
            )
            reservation_id = cursor.lastrowid
        if reservation_id is None:  # pragma: no cover - sqlite always sets it after an INSERT
            raise ReservationError("sqlite did not return a reservation id")
        return Reservation(
            provider=provider, model=model, estimated_tokens=estimated_tokens, id=reservation_id
        )

    def settle(self, reservation: Reservation, used_tokens: int, *, succeeded: bool) -> None:
        """Replace the estimate with ``used_tokens``.

        A failed attempt is charged at least its estimate: the provider may have
        counted it, and under-charging is the error that would break I8.
        Settling twice is a no-op, so a retried settle cannot double-charge.
        """
        if used_tokens < 0:
            raise ReservationError("used_tokens must be >= 0")
        charged = used_tokens if succeeded else max(used_tokens, reservation.estimated_tokens)
        with self._immediate() as conn:
            row = conn.execute(
                "SELECT minute_start, day_start, estimated_tokens, settled FROM quota_reservations"
                " WHERE id = ?",
                (reservation.id,),
            ).fetchone()
            if row is None:
                raise ReservationError(f"unknown reservation {reservation.id}")
            minute_start, day_start, estimated, settled = row
            if settled:
                return
            # UPDATE, not upsert: a window pruned since the reservation needs no correction.
            conn.execute(
                "UPDATE quota_windows SET tokens = tokens + ? WHERE provider = ? AND model = ?"
                " AND ((window_kind = 'minute' AND window_start = ?)"
                " OR (window_kind = 'day' AND window_start = ?))",
                (charged - estimated, reservation.provider, reservation.model, minute_start, day_start),
            )
            conn.execute("UPDATE quota_reservations SET settled = 1 WHERE id = ?", (reservation.id,))

    @contextmanager
    def _immediate(self) -> Iterator[sqlite3.Connection]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    @staticmethod
    def _usage(conn: sqlite3.Connection, provider: str, model: str, kind: str, start: str) -> _Usage:
        row = conn.execute(
            "SELECT requests, tokens FROM quota_windows"
            " WHERE provider = ? AND model = ? AND window_kind = ? AND window_start = ?",
            (provider, model, kind, start),
        ).fetchone()
        return _Usage(requests=row[0], tokens=row[1]) if row else _Usage(requests=0, tokens=0)

    @staticmethod
    def _charge(conn: sqlite3.Connection, provider: str, model: str, windows: _Windows, tokens: int) -> None:
        for kind, start in (("minute", windows.minute), ("day", windows.day)):
            conn.execute(
                "INSERT INTO quota_windows (provider, model, window_kind, window_start, requests, tokens)"
                " VALUES (?, ?, ?, ?, 1, ?)"
                " ON CONFLICT (provider, model, window_kind, window_start)"
                " DO UPDATE SET requests = requests + 1, tokens = tokens + excluded.tokens",
                (provider, model, kind, start, tokens),
            )

    @staticmethod
    def _prune(conn: sqlite3.Connection, windows: _Windows) -> None:
        """Drop minute windows and settled reservations from earlier days so the tables stay small.

        Day windows are kept: they are the audit trail of what each day cost.
        """
        conn.execute(
            "DELETE FROM quota_windows WHERE window_kind = 'minute' AND window_start < ?", (windows.day,)
        )
        conn.execute("DELETE FROM quota_reservations WHERE settled = 1 AND day_start < ?", (windows.day,))
