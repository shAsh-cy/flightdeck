"""Waiting out a per-minute limit. A daily one still stops the run (exit 75)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from flightdeck.contracts.ports import Provider
from flightdeck.quota.ledger import MinuteLimitError
from flightdeck_core.types import Context, Frame

__all__ = ["WaitingProvider"]

logger = logging.getLogger(__name__)


class WaitingProvider:
    """A provider that waits for the next minute when the ledger's minute is used up.

    A refused reservation sent nothing, so asking again is not a retry of a request and
    costs nothing. Each wait ends in a new window; a request too large for any window is
    refused by the ledger with another error, so the loop ends.
    """

    __slots__ = ("_inner", "_sleep")

    def __init__(self, inner: Provider, sleep: Callable[[float], Awaitable[None]]) -> None:
        self._inner = inner
        self._sleep = sleep

    @property
    def name(self) -> str:
        return self._inner.name

    async def complete(self, ctx: Context, request: Frame) -> Frame:
        while True:
            try:
                return await self._inner.complete(ctx, request)
            except MinuteLimitError as limit:
                logger.info("%s; waiting %.1f s", limit, limit.retry_after_s)
                await self._sleep(limit.retry_after_s)

    async def aclose(self) -> None:
        await self._inner.aclose()
