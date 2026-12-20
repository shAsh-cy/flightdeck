"""``run_http_proxy``: the body of ``flightdeck proxy --upstream URL`` in process mode.

The proxy joins a trajectory hosted by the gateway, as the stdio proxy does,
and listens on 127.0.0.1 for an agent that speaks MCP Streamable HTTP. Every
POSTed message runs through the trajectory's tool pipeline; forwarded ones are
POSTed to the upstream URL. One proxy process is one trajectory: every session
a client opens through it adds to that trajectory's steps. It serves until
``until`` returns (the CLI waits for an interrupt) and exits 0, or ExitCode.ERROR
when it could not start.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Final, Protocol

import httpx

from flightdeck.contracts.errors import FlightdeckError
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.proxy.http_upstream import HttpUpstream, check_upstream_url, upstream_client
from flightdeck.proxy.hub import HubCoordinator, HubIncidents, fetch_hub_info, hub_client
from flightdeck.proxy.relay import HubContext
from flightdeck_core.http_listener import StreamableHttpListener, rpc_error
from flightdeck_core.local_callers import LOOPBACK_HOSTS, AsgiApp, LocalCallersOnly, Receive, Scope, Send
from flightdeck_core.streamable_http import JSON, CallScope
from flightdeck_core.types import Context, ContextFactory, Exchanger, Frame, Upstream

__all__ = [
    "HttpProxyOptions",
    "HttpSessionFactory",
    "Listening",
    "ServeLoopback",
    "guarded",
    "run_http_proxy",
]

FORBIDDEN: Final = 403
_REFUSAL: Final = rpc_error(None, -32600, "requests from web pages are refused")

_log = logging.getLogger(__name__)


class Listening(Protocol):
    """A server accepting connections on 127.0.0.1 (gateway.server.RunningGateway)."""

    @property
    def url(self) -> str: ...

    @property
    def task(self) -> asyncio.Task[None]:
        """Ends when the server stops, for example on an interrupt."""
        ...

    async def aclose(self) -> None: ...


class ServeLoopback(Protocol):
    """gateway.server.serve_gateway: serve an ASGI app on 127.0.0.1 and return once it
    accepts connections. Injected so the proxy does not import the gateway."""

    def __call__(self, app: AsgiApp, port: int, /) -> Awaitable[Listening]: ...


class HttpSessionFactory(Protocol):
    """The tool pipeline of the joined trajectory, ending in ``upstream`` (record) or in
    the cassette (replay). Built in runner/toolside.py, wired in cli/compose.py."""

    def __call__(self, hub: HubContext, upstream: Upstream, /) -> Exchanger: ...


async def _context_from_session(frame: Frame) -> Context:
    raise FlightdeckError(f"tool frame {frame.method!r} bypassed the trajectory session")


async def _refuse(scope: Scope, receive: Receive, send: Send) -> None:  # noqa: ARG001 - ASGI signature
    headers = [(b"content-type", JSON.encode())]
    await send({"type": "http.response.start", "status": FORBIDDEN, "headers": headers})
    await send({"type": "http.response.body", "body": _REFUSAL})


def guarded(app: AsgiApp) -> AsgiApp:
    """``app`` behind the same local-callers guard as the gateway: loopback Host names
    only, and no Origin header."""
    return LocalCallersOnly(app, allowed_hosts=LOOPBACK_HOSTS, refusal=_refuse)


@dataclass(frozen=True, slots=True, kw_only=True)
class HttpProxyOptions:
    """Everything run_http_proxy needs. The CLI fills in the URLs, token and port; the
    composition root supplies session_factory and serve."""

    upstream_url: str
    hub_url: str
    """The gateway, for example http://127.0.0.1:8765. Loopback only."""
    token: str
    session_factory: HttpSessionFactory
    serve: ServeLoopback
    until: Callable[[Listening], Awaitable[None]]
    """Called once the listener accepts connections; the proxy stops when it returns."""
    port: int = 0
    context_for: ContextFactory = field(default=_context_from_session)
    hub_transport: httpx.AsyncBaseTransport | None = None
    """Tests route hub calls through httpx.ASGITransport; None means real loopback HTTP."""
    upstream_transport: httpx.AsyncBaseTransport | None = None


async def _serve(options: HttpProxyOptions, client: httpx.AsyncClient) -> None:
    info = await fetch_hub_info(client, options.token)
    hub = HubContext(
        info=info,
        coordinator=HubCoordinator(client, options.token),
        incidents=HubIncidents(client, options.token),
    )
    calls = CallScope()
    upstream = HttpUpstream(options.upstream_url, calls, upstream_client(options.upstream_transport))
    try:
        exchanger = options.session_factory(hub, upstream)
        listener = StreamableHttpListener(exchanger, options.context_for, calls, upstream)
        listening = await options.serve(guarded(listener), options.port)
        try:
            await options.until(listening)
        finally:
            await listening.aclose()
    finally:
        await upstream.aclose()


async def run_http_proxy(options: HttpProxyOptions) -> int:
    """Serve until ``options.until`` returns. Returns ExitCode.OK, or ExitCode.ERROR when
    the proxy could not join the trajectory or start listening."""
    try:
        check_upstream_url(options.upstream_url)
        async with hub_client(options.hub_url, options.hub_transport) as client:
            await _serve(options, client)
    except FlightdeckError as exc:
        _log.error("proxy stopped: %s", exc)
        return ExitCode.ERROR
    except Exception:  # noqa: BLE001 - process boundary: report and exit
        _log.exception("proxy crashed")
        return ExitCode.ERROR
    return ExitCode.OK
