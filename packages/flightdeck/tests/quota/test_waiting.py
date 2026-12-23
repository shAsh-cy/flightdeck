"""WaitingProvider: a used-up minute is waited out, a used-up day stops the run."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from flightdeck.contracts.config import Limits
from flightdeck.contracts.errors import QuotaExhaustedError
from flightdeck.quota import SqliteQuotaLedger, WaitingProvider
from flightdeck_core.types import Channel, Context, Direction, Era, Frame, FrameKind

REQUEST = Frame(channel=Channel.MODEL, direction=Direction.TO_UPSTREAM, kind=FrameKind.REQUEST, body=b"{}")
CONTEXT = Context(
    channel=Channel.MODEL,
    era=Era.OPENAI_CHAT,
    run_id="r",
    task_id="t",
    trial_index=0,
    step_index=0,
    virtual_time_ms=0,
)


class Metered:
    """A provider that only reserves its request and echoes it."""

    name = "groq"

    def __init__(self, ledger: SqliteQuotaLedger) -> None:
        self._ledger = ledger
        self.closed = False

    async def complete(self, ctx: Context, request: Frame) -> Frame:
        del ctx
        self._ledger.reserve("groq", "m1", 10)
        return request

    async def aclose(self) -> None:
        self.closed = True
        self._ledger.close()


async def test_a_minute_limit_waits_and_a_daily_limit_stops(tmp_path: Path) -> None:
    now = [datetime(2026, 12, 19, 10, 30, 15, tzinfo=UTC)]
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        now[0] += timedelta(seconds=seconds)

    limits = Limits(requests_per_minute=2, requests_per_day=5)
    inner = Metered(SqliteQuotaLedger(tmp_path / "q.sqlite", {("groq", "m1"): limits}, lambda: now[0]))
    provider = WaitingProvider(inner, sleep)
    for _ in range(5):
        assert await provider.complete(CONTEXT, REQUEST) is REQUEST
    assert waits == [45.0, 60.0], "one wait per used-up minute"
    with pytest.raises(QuotaExhaustedError, match="requests per day"):
        await provider.complete(CONTEXT, REQUEST)
    assert len(waits) == 2
    assert provider.name == "groq"
    await provider.aclose()
    assert inner.closed
