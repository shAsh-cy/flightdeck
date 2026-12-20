"""Moving messages between the agent and the tool server, and the seams for stages.

``run_proxy`` builds a ProxySession from a ProxySessionFactory. The default is a
RelaySession, which hands each message to a MessageHandler per direction. The
default handlers forward unchanged bytes; the composition root replaces them
(or the whole session) with the interceptor pipeline, the cassette stage writing
to the hub's spool, and the fault stage.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass
from typing import Final, Protocol

from flightdeck.contracts.ports import TrajectoryCoordinator
from flightdeck.proxy.hub import HubInfo
from flightdeck_core.types import Transport

__all__ = [
    "PASS_THROUGH",
    "Handlers",
    "HandlersFactory",
    "HubContext",
    "IncidentReporter",
    "MessageHandler",
    "MessageSink",
    "PassThrough",
    "ProxySession",
    "ProxySessionFactory",
    "RelaySession",
    "ServerTransport",
    "relay_sessions",
]

DRAIN_TIMEOUT_S: Final = 5.0
"""How long the tool server gets to flush its last responses after the agent hangs up."""


class IncidentReporter(Protocol):
    async def report(self, message: str) -> None:
        """Tell the trajectory's owner about an infrastructure failure."""
        ...


@dataclass(frozen=True, slots=True)
class HubContext:
    """The trajectory this proxy joined: its settings, the shared step coordinator and
    where to report infrastructure failures."""

    info: HubInfo
    coordinator: TrajectoryCoordinator
    incidents: IncidentReporter | None = None


class MessageSink(Protocol):
    async def write_message(self, message: bytes) -> None: ...


class MessageHandler(Protocol):
    """Decides what happens to one message travelling in one direction."""

    async def handle(self, message: bytes, forward: MessageSink, reply: MessageSink) -> None:
        """Pass ``message`` on with ``forward``, answer it with ``reply`` (for example
        a replayed response), or both (for example forward and record)."""
        ...


class PassThrough:
    """Forwards the same bytes object it was given (I10)."""

    async def handle(self, message: bytes, forward: MessageSink, reply: MessageSink) -> None:  # noqa: ARG002 - protocol signature
        await forward.write_message(message)


PASS_THROUGH: Final = PassThrough()


@dataclass(frozen=True, slots=True)
class Handlers:
    to_server: MessageHandler = PASS_THROUGH
    """Messages from the agent (requests, notifications, responses to server requests)."""
    to_client: MessageHandler = PASS_THROUGH
    """Messages from the tool server."""


class ServerTransport(Transport, Protocol):
    """The tool server's stdio: a Transport that can also close just its input."""

    async def close_write(self) -> None:
        """Close the server's stdin, keep reading its stdout."""
        ...


class ProxySession(Protocol):
    async def run(self, client: Transport, server: ServerTransport) -> None:
        """Move messages until the tool server stops talking."""
        ...


class ProxySessionFactory(Protocol):
    def __call__(self, hub: HubContext) -> ProxySession: ...


class HandlersFactory(Protocol):
    def __call__(self, hub: HubContext) -> Handlers: ...


async def _pump(source: Transport, handler: MessageHandler, forward: MessageSink, reply: MessageSink) -> None:
    while (message := await source.read_message()) is not None:
        await handler.handle(message, forward, reply)


class RelaySession:
    """Two pumps. Messages in one direction are handled strictly in arrival order, so
    step numbers follow the order requests arrive (interceptor.md 3.2, rule 4)."""

    __slots__ = ("_drain_timeout_s", "_handlers")

    def __init__(self, handlers: Handlers, drain_timeout_s: float = DRAIN_TIMEOUT_S) -> None:
        self._handlers = handlers
        self._drain_timeout_s = drain_timeout_s

    async def run(self, client: Transport, server: ServerTransport) -> None:
        up = asyncio.create_task(self._client_to_server(client, server))
        down = asyncio.create_task(_pump(server, self._handlers.to_client, client, server))
        try:
            done, _ = await asyncio.wait({up, down}, return_when=asyncio.FIRST_COMPLETED)
            if up in done:
                up.result()
                # The agent hung up and the server's stdin is closed: let it flush its
                # last responses, but do not wait forever for a server that ignores EOF.
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(down, self._drain_timeout_s)
            else:
                down.result()
        finally:
            for task in (up, down):
                task.cancel()
            await asyncio.gather(up, down, return_exceptions=True)

    async def _client_to_server(self, client: Transport, server: ServerTransport) -> None:
        await _pump(client, self._handlers.to_server, server, client)
        await server.close_write()


def relay_sessions(
    handlers: HandlersFactory, drain_timeout_s: float = DRAIN_TIMEOUT_S
) -> ProxySessionFactory:
    """A ProxySessionFactory that builds RelaySessions with handlers made per trajectory."""

    def factory(hub: HubContext) -> ProxySession:
        return RelaySession(handlers(hub), drain_timeout_s)

    return factory
