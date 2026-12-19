"""In-process trajectory coordinator."""

from __future__ import annotations

from collections import Counter

from flightdeck.contracts.ports import Clock, StepTicket
from flightdeck_core.types import Channel

__all__ = ["LocalCoordinator"]


class LocalCoordinator:
    """Implements flightdeck.contracts.ports.TrajectoryCoordinator for one trajectory.

    One step counter across both channels, so the hash chain orders model and
    tool exchanges as they happened; occurrences count per (channel, key), so a
    retried request is matched with the second recording. ``begin`` has no
    await, so concurrent exchanges on one event loop get tickets in the order
    they ask for them.
    """

    __slots__ = ("_clock", "_next_step", "_seen")

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._next_step = 0
        self._seen: Counter[tuple[Channel, str]] = Counter()

    async def begin(self, channel: Channel, key: str) -> StepTicket:
        ticket = StepTicket(
            step=self._next_step, occurrence=self._seen[channel, key], vt_ms=self._clock.now_ms()
        )
        self._next_step += 1
        self._seen[channel, key] += 1
        return ticket
