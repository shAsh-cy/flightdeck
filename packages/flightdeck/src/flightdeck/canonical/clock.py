"""Virtual time. The only clock tool servers, replay and the harness may use."""

from __future__ import annotations

import asyncio


class VirtualClock:
    """A per-trial clock that moves only when told to.

    ``sleep`` is what agents get as their sleep function inside the harness: it
    advances virtual time instantly and yields once so other tasks can run.
    """

    __slots__ = ("_now_ms",)

    def __init__(self, start_ms: int = 0) -> None:
        if start_ms < 0:
            raise ValueError("start_ms must be >= 0")
        self._now_ms = start_ms

    def now_ms(self) -> int:
        return self._now_ms

    def advance(self, ms: int) -> None:
        if ms < 0:
            raise ValueError("virtual time cannot move backwards")
        self._now_ms += ms

    async def sleep(self, seconds: float) -> None:
        if seconds < 0:
            raise ValueError("cannot sleep for a negative duration")
        self.advance(round(seconds * 1000))
        await asyncio.sleep(0)
