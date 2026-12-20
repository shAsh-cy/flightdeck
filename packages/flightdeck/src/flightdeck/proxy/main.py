"""``run_proxy``: the body of ``flightdeck proxy -- <server command>`` in process mode.

The proxy joins a trajectory hosted by the gateway (``/hub/{token}``), starts
the tool server (child.py: no shell, scrubbed environment, resource limits, a
socket guard that is not an OS sandbox), and relays stdio between the agent and
the server through a ProxySession. It is a process boundary: every error ends
up as an exit code and a log line, never as a traceback on the agent's stdio.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Final

import httpx

from flightdeck.contracts.errors import FlightdeckError, ToolServerError
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.proxy.child import ResourceLimits, child_environment, spawn_tool_server
from flightdeck.proxy.hub import HubCoordinator, HubIncidents, fetch_hub_info, hub_client
from flightdeck.proxy.relay import Handlers, HubContext, ProxySession, ProxySessionFactory, relay_sessions
from flightdeck.proxy.stdio import StreamTransport, open_stdio

__all__ = ["ProxyOptions", "run_proxy"]

STOP_TIMEOUT_S: Final = 5.0
_SIGNAL_EXIT_BASE: Final = 128

_log = logging.getLogger(__name__)

type StdioFactory = Callable[[], Awaitable[StreamTransport]]


def _pass_through(hub: HubContext) -> Handlers:  # noqa: ARG001 - HandlersFactory signature
    return Handlers()


def _parent_environment() -> dict[str, str]:
    return dict(os.environ)


@dataclass(frozen=True, slots=True, kw_only=True)
class ProxyOptions:
    """Everything run_proxy needs. The CLI fills in command, hub_url and token; the
    composition root supplies session_factory."""

    command: tuple[str, ...]
    hub_url: str
    """The gateway, for example http://127.0.0.1:8765. Loopback only."""
    token: str
    session_factory: ProxySessionFactory = field(default_factory=lambda: relay_sessions(_pass_through))
    environ: Mapping[str, str] = field(default_factory=_parent_environment)
    """The proxy's environment; the server gets an allow-listed subset of it."""
    limits: ResourceLimits = field(default_factory=ResourceLimits)
    hub_transport: httpx.AsyncBaseTransport | None = None
    """Tests route hub calls through httpx.ASGITransport; None means real loopback HTTP."""
    stdio: StdioFactory = open_stdio
    stop_timeout_s: float = STOP_TIMEOUT_S


def _exit_code(returncode: int) -> int:
    """A child killed by signal N reports -N; shells report that as 128 + N."""
    return returncode if returncode >= 0 else _SIGNAL_EXIT_BASE - returncode


async def _stop(process: asyncio.subprocess.Process, timeout_s: float) -> int:
    """Wait for the server to exit after its stdin closed; terminate, then kill, if it does not."""
    for escalate in (process.terminate, process.kill):
        try:
            return await asyncio.wait_for(process.wait(), timeout_s)
        except TimeoutError:
            # It may exit between the timeout and the signal; that is the outcome wanted.
            with contextlib.suppress(ProcessLookupError):
                escalate()
    return await process.wait()


async def _serve(options: ProxyOptions, session: ProxySession, agent: StreamTransport) -> int:
    process = await spawn_tool_server(options.command, child_environment(options.environ), options.limits)
    if process.stdin is None or process.stdout is None:  # pragma: no cover - PIPE always sets both
        raise ToolServerError("the tool server has no stdio pipes")
    server = StreamTransport(process.stdout, process.stdin)
    try:
        await session.run(agent, server)
    finally:
        await server.close_write()
        returncode = await _stop(process, options.stop_timeout_s)
    return _exit_code(returncode)


async def _relay(options: ProxyOptions, client: httpx.AsyncClient) -> int:
    info = await fetch_hub_info(client, options.token)
    hub = HubContext(
        info=info,
        coordinator=HubCoordinator(client, options.token),
        incidents=HubIncidents(client, options.token),
    )
    session = options.session_factory(hub)
    agent = await options.stdio()
    try:
        return await _serve(options, session, agent)
    finally:
        await agent.aclose()


async def run_proxy(options: ProxyOptions) -> int:
    """Run the proxy until the tool server exits. Returns the server's exit code, or
    ExitCode.ERROR when the proxy itself failed."""
    try:
        async with hub_client(options.hub_url, options.hub_transport) as client:
            return await _relay(options, client)
    except FlightdeckError as exc:
        _log.error("proxy stopped: %s", exc)
        return ExitCode.ERROR
    except Exception:  # noqa: BLE001 - process boundary: report and exit, never crash on the agent's stdio
        _log.exception("proxy crashed")
        return ExitCode.ERROR
