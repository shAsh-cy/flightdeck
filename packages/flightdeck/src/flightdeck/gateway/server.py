"""Serving the gateway over HTTP, on the loopback interface only."""

from __future__ import annotations

import asyncio
import socket
from dataclasses import dataclass
from typing import Final

import uvicorn
from starlette.types import ASGIApp

from flightdeck.contracts.errors import ConfigError, InfrastructureError

__all__ = ["LOOPBACK", "RunningGateway", "serve_gateway"]

LOOPBACK: Final = "127.0.0.1"
_STARTUP_POLL_S: Final = 0.005
_KEEP_ALIVE_S: Final = 3600
"""uvicorn drops a connection after 5 s without a request, and a trajectory is often
quiet for longer while a model answers. The clients are local and few, and idle
connections are closed at shutdown, so they are kept."""


@dataclass(frozen=True, slots=True)
class RunningGateway:
    """A gateway being served. ``port`` is the bound port, useful when 0 was asked for."""

    server: uvicorn.Server
    task: asyncio.Task[None]
    port: int

    @property
    def url(self) -> str:
        return f"http://{LOOPBACK}:{self.port}"

    async def aclose(self) -> None:
        """Stop accepting, finish in-flight requests and wait for the server to stop."""
        self.server.should_exit = True
        await self.task


def _bind(host: str, port: int) -> socket.socket:
    """Bind the listening socket here rather than in uvicorn, which exits the process
    when it cannot bind; this way a busy port is an ordinary error."""
    # IPPROTO_TCP explicitly: asyncio sets TCP_NODELAY on accepted connections only
    # when the socket's proto says TCP. Without it Nagle's algorithm and delayed ACKs
    # added about 40 ms to every small response (measured in docs/PERF.md).
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((host, port))
    except OSError as exc:
        sock.close()
        raise InfrastructureError(f"cannot listen on {host}:{port}: {exc.strerror}") from exc
    return sock


async def serve_gateway(app: ASGIApp, port: int, host: str = LOOPBACK) -> RunningGateway:
    """Start serving ``app`` and return once it accepts connections.

    Only 127.0.0.1 is accepted: the gateway forwards to paid model APIs with the
    developer's keys and must not be reachable from the network.
    """
    if host != LOOPBACK:
        raise ConfigError(f"the gateway listens on {LOOPBACK} only, not {host!r}")
    sock = _bind(host, port)
    config = uvicorn.Config(
        app, lifespan="off", log_level="warning", access_log=False, server_header=False, date_header=False,
        timeout_keep_alive=_KEEP_ALIVE_S,
    )  # fmt: skip
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve(sockets=[sock]))
    while not server.started:
        if task.done():
            sock.close()
            await task
            raise InfrastructureError("the gateway server stopped during startup")
        await asyncio.sleep(_STARTUP_POLL_S)
    return RunningGateway(server=server, task=task, port=sock.getsockname()[1])
