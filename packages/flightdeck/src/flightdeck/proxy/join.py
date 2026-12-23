"""Joining a trajectory the gateway hosts: its settings, its step tickets, its incident line."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx

from flightdeck.proxy.hub import HubCoordinator, HubIncidents, fetch_hub_info, hub_client
from flightdeck.proxy.relay import HubContext
from flightdeck.proxy.tickets import TicketLine

__all__ = ["join_hub"]


@asynccontextmanager
async def join_hub(
    hub_url: str, token: str, transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[HubContext]:
    """The trajectory's HubContext while the proxy is joined to it. Step tickets go over
    their own connection (TicketLine); with a ``transport``, everything goes through it."""
    async with hub_client(hub_url, transport) as client:
        info = await fetch_hub_info(client, token)
        incidents = HubIncidents(client, token)
        if transport is not None:
            yield HubContext(info=info, coordinator=HubCoordinator(client, token), incidents=incidents)
            return
        tickets = TicketLine(hub_url, token)
        try:
            yield HubContext(info=info, coordinator=tickets, incidents=incidents)
        finally:
            await tickets.aclose()
