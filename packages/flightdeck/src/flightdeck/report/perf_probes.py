"""What the perf harness measures: probes that open a session and time round trips.

A Probe opens whatever it needs (a subprocess, a client) in ``session`` and
yields one awaitable round trip; the harness owns warmup, iterations and timing.
The two floors live here. Measurements through Flightdeck are registered in
perf_registry.py by the lead, because the proxy and gateway are built in parallel.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Final, Protocol

import httpx
from mcp import Client, StdioServerParameters

from flightdeck.report.errors import ReportError
from flightdeck.report.perf_servers import CHAT_PATH, ECHO_TOOL, LOOPBACK

type RoundTrip = Callable[[], Awaitable[object]]
type StageProbe = Callable[[], object]
"""One call of one pipeline stage on a representative frame, timed in a tight loop. A
stage that is a coroutine in the pipeline returns its awaitable; the harness awaits it."""

SERVERS_MODULE: Final[str] = "flightdeck.report.perf_servers"
CHAT_REQUEST: Final[bytes] = b'{"model":"perf","messages":[{"role":"user","content":"ping"}]}'
STARTUP_TIMEOUT_S: Final[float] = 30.0
ROUND_TRIP_TIMEOUT_S: Final[float] = 60.0
"""A measured call that stalls is a sample in the tail, not a reason to abort the run;
httpx's default of 5 s ended a run on a loaded machine."""


class Probe(Protocol):
    def session(self) -> AbstractAsyncContextManager[RoundTrip]:
        """Set up, yield one round trip to time, and tear down."""
        ...


class McpStdioFloor:
    """MCP SDK client to an MCP SDK server in a subprocess, over stdio: one tools/call.
    ``server`` is the perf_servers mode to start: "mcp", or "relay" for the same server
    behind a process that only copies bytes."""

    def __init__(self, python: str, server: str = "mcp") -> None:
        self._python = python
        self._server = server

    @asynccontextmanager
    async def session(self) -> AsyncIterator[RoundTrip]:
        params = StdioServerParameters(command=self._python, args=["-m", SERVERS_MODULE, self._server])
        async with Client(params) as client:

            async def call() -> object:
                return await client.call_tool(ECHO_TOOL, {"text": "ping"})

            yield call


class HttpFloor:
    """httpx to an OpenAI-compatible stub served by uvicorn in a subprocess on 127.0.0.1."""

    def __init__(self, python: str) -> None:
        self._python = python

    @asynccontextmanager
    async def session(self) -> AsyncIterator[RoundTrip]:
        process = await asyncio.create_subprocess_exec(
            self._python, "-m", SERVERS_MODULE, "http", stdout=asyncio.subprocess.PIPE
        )
        try:
            port = await announced_port(process)
            # trust_env off: a proxy variable in the environment must not reroute loopback traffic.
            async with httpx.AsyncClient(
                base_url=f"http://{LOOPBACK}:{port}", trust_env=False, timeout=ROUND_TRIP_TIMEOUT_S
            ) as client:

                async def call() -> object:
                    response = await client.post(CHAT_PATH, content=CHAT_REQUEST)
                    return response.raise_for_status()

                yield call
        finally:
            if process.returncode is None:
                process.terminate()
            await process.wait()


async def announced_port(process: asyncio.subprocess.Process) -> int:
    if process.stdout is None:
        raise ReportError("the HTTP stub has no stdout")
    line = await asyncio.wait_for(process.stdout.readline(), STARTUP_TIMEOUT_S)
    try:
        return int(line)
    except ValueError as exc:
        raise ReportError(f"the HTTP stub did not announce a port: {line!r}") from exc
