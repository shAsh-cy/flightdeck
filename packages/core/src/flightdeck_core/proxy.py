"""Pump MCP messages between a client transport, an Exchanger and a server transport.

ProxySession reads the client side and hands every message to the Exchanger
(normally a Pipeline). TransportUpstream is the Upstream at the end of that
pipeline: it writes to the server transport and matches responses to requests
by JSON-RPC id. Neither ever re-encodes a message.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Final

import msgspec

from flightdeck_core.errors import TransportClosedError
from flightdeck_core.framing import classify, frame_from_info, request_id_of
from flightdeck_core.types import (
    Channel,
    Context,
    ContextFactory,
    Direction,
    Exchanger,
    Frame,
    FrameKind,
    Transport,
)

__all__ = ["ProxySession", "ServerMessageHandler", "TransportUpstream", "run_proxy"]

type ServerMessageHandler = Callable[[bytes], Awaitable[None]]
"""Receives server messages that answer no pending request, as raw bytes."""

_ID_KEY: Final = msgspec.json.Encoder()


def _id_key(message_id: object) -> bytes:
    # Encoded form, so 1 and "1" stay distinct and object ids remain hashable.
    return _ID_KEY.encode(message_id)


class ProxySession:
    """Reads the client transport and runs every message through ``exchanger``.

    Requests run concurrently and each response is written to the client as
    soon as it is ready. Each request runs until it first suspends before the
    next message is read, so the context factory sees messages in arrival
    order, and when no stage suspends before forwarding, so does the server.
    Notifications, client responses to server requests and unknown frames go
    through the exchanger too (so they can be recorded) but are awaited before
    the next message is read.

    An exception from the exchanger ends the session: ``run`` raises it inside
    an ExceptionGroup after cancelling the other in-flight exchanges.
    """

    __slots__ = ("_channel", "_client", "_context_for", "_exchanger")

    def __init__(
        self,
        client: Transport,
        exchanger: Exchanger,
        context_for: ContextFactory,
        channel: Channel = Channel.TOOL,
    ) -> None:
        self._client = client
        self._exchanger = exchanger
        self._context_for = context_for
        self._channel = channel

    async def _exchange(self, frame: Frame) -> None:
        response = await self._exchanger.exchange(frame, self._context_for)
        if response is not None:
            # A client that left while its request was in flight cannot be
            # answered; the exchange itself has completed, so this is not an error.
            with contextlib.suppress(TransportClosedError):
                await self._client.write_message(response.body)

    async def run(self) -> None:
        """Pump until the client closes its side and every in-flight request is answered."""
        async with asyncio.TaskGroup() as group:
            while (body := await self._client.read_message()) is not None:
                info = classify(body)
                frame = frame_from_info(self._channel, Direction.TO_UPSTREAM, body, info)
                if info.kind is FrameKind.REQUEST:
                    group.create_task(self._exchange(frame))
                    # Let the new exchange run to its first real suspension (normally
                    # the wait for the server's response) before reading on, so a
                    # later notification cannot overtake the request it refers to.
                    await asyncio.sleep(0)
                else:
                    await self._exchange(frame)


class TransportUpstream:
    """Upstream that forwards frames to an MCP server over a byte transport.

    ``run`` must be running for responses to arrive. Server messages that match
    no pending request (server notifications and server requests) go to
    ``on_server_message``; by default they are written to ``client`` unchanged.
    When the server stream ends, pending and later requests fail with
    TransportClosedError.
    """

    __slots__ = ("_client", "_closed", "_on_server_message", "_pending", "_server")

    def __init__(
        self,
        server: Transport,
        client: Transport,
        on_server_message: ServerMessageHandler | None = None,
    ) -> None:
        self._server = server
        self._client = client
        self._on_server_message = on_server_message or self._to_client
        # A deque per id tolerates a client that reuses an id while a request is
        # in flight: responses are matched first in, first out.
        self._pending: dict[bytes, deque[asyncio.Future[Frame]]] = {}
        self._closed = False

    async def _to_client(self, body: bytes) -> None:
        # Once the client has gone, nobody can receive a server message; dropping
        # it is the only option and must not fail the server pump.
        with contextlib.suppress(TransportClosedError):
            await self._client.write_message(body)

    async def forward(self, ctx: Context, request: Frame) -> Frame | None:  # noqa: ARG002 - Upstream protocol
        """Write ``request``; for requests, wait for and return the matching response."""
        if self._closed:
            raise TransportClosedError("the server stream has ended")
        if request.kind is not FrameKind.REQUEST:
            await self._server.write_message(request.body)
            return None
        key = _id_key(request_id_of(request.body))
        waiter: asyncio.Future[Frame] = asyncio.get_running_loop().create_future()
        self._pending.setdefault(key, deque()).append(waiter)
        try:
            await self._server.write_message(request.body)
            return await waiter
        finally:
            self._forget(key, waiter)

    def _forget(self, key: bytes, waiter: asyncio.Future[Frame]) -> None:
        waiters = self._pending.get(key)
        if waiters is not None and waiter in waiters:
            waiters.remove(waiter)
            if not waiters:
                del self._pending[key]

    def _resolve(self, body: bytes) -> bool:
        info = classify(body)
        if info.kind is not FrameKind.RESPONSE:
            return False
        key = _id_key(info.id)
        waiters = self._pending.get(key)
        if not waiters:
            return False
        waiter = waiters.popleft()
        if not waiters:
            del self._pending[key]
        waiter.set_result(frame_from_info(Channel.TOOL, Direction.TO_CLIENT, body, info))
        return True

    def _fail_pending(self) -> None:
        self._closed = True
        for waiters in self._pending.values():
            for waiter in waiters:
                if not waiter.done():
                    waiter.set_exception(TransportClosedError("the server stream ended before responding"))
        self._pending.clear()

    async def run(self) -> None:
        """Read server messages until the server stream ends."""
        try:
            while (body := await self._server.read_message()) is not None:
                if not self._resolve(body):
                    await self._on_server_message(body)
        finally:
            self._fail_pending()

    async def aclose(self) -> None:
        """Close the server transport; ``run`` then ends and pending requests fail."""
        await self._server.aclose()


async def run_proxy(session: ProxySession, upstream: TransportUpstream) -> None:
    """Run both pumps until the client closes, then close the server side.

    If the server stream ends first, pending requests fail and the session
    raises; the server side is closed in every case.
    """
    async with asyncio.TaskGroup() as group:
        group.create_task(upstream.run())
        try:
            await session.run()
        finally:
            await upstream.aclose()
