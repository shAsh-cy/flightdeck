"""Microbenchmarks for the flightdeck-core hot path.

Run: ~/.local/bin/uv run python packages/core/benchmarks/bench_framing.py [--quick]

Prints nanoseconds per operation (best of several repeats) for framing, the
pipeline with no-op stages, a proxied round trip over in-memory transports, and
an MCP SDK tool call served through the SDK bridge and, for comparison,
through the SDK stdio server over AsyncFile pipes (ADR 0006).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from collections.abc import Awaitable, Callable

import anyio
from mcp.client import Client
from mcp.server.mcpserver import MCPServer
from mcp.server.stdio import stdio_server

from flightdeck_core.framing import classify, make_frame
from flightdeck_core.pipeline import NoopPolicyStage, Pipeline
from flightdeck_core.proxy import ProxySession, TransportUpstream, run_proxy
from flightdeck_core.sdk_bridge import ClientTransport, serve
from flightdeck_core.transports import memory_pair, open_pipe_transport
from flightdeck_core.types import Channel, Context, Direction, Era, Frame, InjectedFault, Transport

REQUEST = (
    b'{"jsonrpc":"2.0","id":42,"method":"tools/call","params":{"name":"search_orders","arguments":'
    b'{"customer":"c-1009","status":"shipped","limit":20},"_meta":{"io.modelcontextprotocol/protocolVersion":'
    b'"2026-07-28","io.modelcontextprotocol/clientInfo":{"name":"loop","version":"0.1.0"},'
    b'"io.modelcontextprotocol/clientCapabilities":{}}}}'
)
RESPONSE = (
    b'{"jsonrpc":"2.0","id":42,"result":{"content":[{"type":"text","text":"'
    + b"order o-1 shipped; " * 50
    + b'"}],"isError":false}}'
)
NOTIFICATION = b'{"jsonrpc":"2.0","method":"notifications/initialized"}'
CONTEXT = Context(
    channel=Channel.TOOL,
    era=Era.MCP_2026_07_28,
    run_id="bench",
    task_id="bench",
    trial_index=0,
    step_index=0,
    virtual_time_ms=0,
)


def _best_ns(run: Callable[[int], float], loops: int, repeats: int) -> float:
    return min(run(loops) for _ in range(repeats)) / loops


def _sync(operation: Callable[[], object]) -> Callable[[int], float]:
    def run(loops: int) -> float:
        start = time.perf_counter_ns()
        for _ in range(loops):
            operation()
        return time.perf_counter_ns() - start

    return run


def _async(operation: Callable[[], Awaitable[object]]) -> Callable[[int], float]:
    async def timed(loops: int) -> float:
        start = time.perf_counter_ns()
        for _ in range(loops):
            await operation()
        return time.perf_counter_ns() - start

    return lambda loops: asyncio.run(timed(loops))


class _Identity:
    def redact_frame(self, frame: Frame) -> Frame:
        return frame


class _Renderer:
    def render(self, ctx: Context, request: Frame, fault: InjectedFault) -> Frame:  # noqa: ARG002
        return request


class _Fixed:
    def __init__(self, response: Frame) -> None:
        self.response = response

    async def forward(self, ctx: Context, request: Frame) -> Frame | None:  # noqa: ARG002
        return self.response


async def _context_for(frame: Frame) -> Context:  # noqa: ARG001
    return CONTEXT


def _noop_pipeline(upstream: _Fixed | TransportUpstream) -> Pipeline:
    stages = [("policy", NoopPolicyStage()), ("cassette", NoopPolicyStage()), ("faults", NoopPolicyStage())]
    return Pipeline(stages, _Identity(), upstream, _Renderer())


async def _echo_server(server: Transport) -> None:
    while await server.read_message() is not None:
        await server.write_message(RESPONSE)
    await server.aclose()


def _proxied_round_trips(loops: int) -> float:
    async def main() -> float:
        client, client_proxy = memory_pair()
        server_proxy, server = memory_pair()
        upstream = TransportUpstream(server_proxy, client_proxy)
        session = ProxySession(client_proxy, _noop_pipeline(upstream), _context_for)
        async with asyncio.TaskGroup() as group:
            group.create_task(_echo_server(server))
            group.create_task(run_proxy(session, upstream))
            start = time.perf_counter_ns()
            for _ in range(loops):
                await client.write_message(REQUEST)
                await client.read_message()
            elapsed = time.perf_counter_ns() - start
            await client.aclose()
        return elapsed

    return asyncio.run(main())


def _demo_server() -> MCPServer:
    server = MCPServer("bench")

    @server.tool()
    def add(a: int, b: int) -> int:
        return a + b

    return server


async def _timed_calls(client_core: Transport, loops: int) -> float:
    async with Client(ClientTransport(client_core), mode="legacy") as client:
        start = time.perf_counter_ns()
        for _ in range(loops):
            await client.call_tool("add", {"a": 1, "b": 2})
        return time.perf_counter_ns() - start


def _sdk_calls_via_bridge(loops: int) -> float:
    async def main() -> float:
        client_side, server_side = memory_pair()
        serving = asyncio.create_task(serve(_demo_server(), server_side))
        elapsed = await _timed_calls(client_side, loops)
        await serving
        return elapsed

    return asyncio.run(main())


def _sdk_calls_via_async_file(loops: int) -> float:
    """The alternative ADR 0006 rejects: stdio_server over AsyncFile objects on os pipes."""

    async def main() -> float:
        to_server_r, to_server_w = os.pipe()
        to_client_r, to_client_w = os.pipe()
        stdin = anyio.wrap_file(os.fdopen(to_server_r, "r", encoding="utf-8", errors="replace"))
        stdout = anyio.wrap_file(os.fdopen(to_client_w, "w", encoding="utf-8", newline="\n"))
        lowlevel = _demo_server()._lowlevel_server

        async def run_server() -> None:
            async with stdio_server(stdin=stdin, stdout=stdout) as (read, write):
                await lowlevel.run(read, write, lowlevel.create_initialization_options())

        serving = asyncio.create_task(run_server())
        core = await open_pipe_transport(
            os.fdopen(to_client_r, "rb", buffering=0), os.fdopen(to_server_w, "wb", buffering=0)
        )
        elapsed = await _timed_calls(core, loops)
        await serving
        return elapsed

    return asyncio.run(main())


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true", help="fewer loops, for a smoke run")
    scale = 10 if parser.parse_args(argv).quick else 1
    request_frame = make_frame(Channel.TOOL, Direction.TO_UPSTREAM, REQUEST)
    pipeline = _noop_pipeline(_Fixed(make_frame(Channel.TOOL, Direction.TO_CLIENT, RESPONSE)))
    cases: list[tuple[str, Callable[[int], float], int]] = [
        ("classify request (stateless, 329 B)", _sync(lambda: classify(REQUEST)), 200_000),
        ("classify response (1 KB)", _sync(lambda: classify(RESPONSE)), 200_000),
        ("classify notification", _sync(lambda: classify(NOTIFICATION)), 200_000),
        ("classify invalid line", _sync(lambda: classify(b"{not json")), 200_000),
        (
            "make_frame request",
            _sync(lambda: make_frame(Channel.TOOL, Direction.TO_UPSTREAM, REQUEST)),
            200_000,
        ),
        (
            "Pipeline.exchange, 3 no-op stages",
            _async(lambda: pipeline.exchange(request_frame, _context_for)),
            100_000,
        ),
        ("proxied round trip, memory transports", _proxied_round_trips, 10_000),
        ("SDK call_tool via sdk_bridge.serve", _sdk_calls_via_bridge, 500),
        ("SDK call_tool via stdio_server and AsyncFile", _sdk_calls_via_async_file, 500),
    ]
    sys.stdout.write(f"flightdeck-core microbenchmarks (Python {sys.version.split()[0]}), ns per operation\n")
    for name, run, loops in cases:
        sys.stdout.write(f"{name:45s} {_best_ns(run, max(1, loops // scale), 5):>12,.0f}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
