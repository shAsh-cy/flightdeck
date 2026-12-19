"""What one trial pays to get a tool server, measured for ADR 0009.

    uv run python -m flightdeck.runner.spawncost [--trials N]

Two ways of giving each trial its own MCP server are timed from nothing to the
first tool result and back to nothing:

- ``subprocess``: start ``python -m flightdeck.runner.spawncost serve`` over stdio
  with an allow-listed environment, as a stdio tool server would be started;
- ``in_process``: build the server object in this process and serve it over a
  core memory transport, as the harness does (flightdeck_core.sdk_bridge).

Each trial runs the legacy initialize handshake and one tool call. The medians are
printed as JSON. Wall-clock time is read here only to measure; trials never read it.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import statistics
import sys
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Final

import msgspec
from mcp import Client, StdioServerParameters
from mcp.server.mcpserver import MCPServer

from flightdeck_core.sdk_bridge import ClientTransport, serve
from flightdeck_core.transports import memory_pair

MODULE: Final = "flightdeck.runner.spawncost"
# Enough for the interpreter to start and find the installed packages; nothing secret.
_ENV_NAMES: Final = ("PATH", "HOME", "LANG", "VIRTUAL_ENV", "PYTHONPATH", "SYSTEMROOT")


class SpawnCost(msgspec.Struct, frozen=True, kw_only=True):
    trials: int
    subprocess_median_ms: float
    in_process_median_ms: float
    python: str
    platform: str


def build_server() -> MCPServer:
    server = MCPServer("spawncost")

    @server.tool()
    def echo(text: str) -> str:
        return text

    return server


async def _use(client: Client) -> None:
    await client.call_tool("echo", {"text": "ping"})


async def subprocess_trial() -> None:
    env = {name: os.environ[name] for name in _ENV_NAMES if name in os.environ}
    params = StdioServerParameters(command=sys.executable, args=["-m", MODULE, "serve"], env=env)
    async with Client(params, mode="legacy") as client:
        await _use(client)


async def in_process_trial() -> None:
    client_end, server_end = memory_pair()
    served = asyncio.create_task(serve(build_server(), server_end))
    try:
        async with Client(ClientTransport(client_end), mode="legacy") as client:
            await _use(client)
    finally:
        await client_end.aclose()
        await served


async def median_ms(trial: Callable[[], Awaitable[None]], trials: int) -> float:
    """Median over ``trials`` runs, after one unmeasured warm-up run (imports, caches)."""
    await trial()
    samples = []
    for _ in range(trials):
        started = time.perf_counter()
        await trial()
        samples.append((time.perf_counter() - started) * 1000)
    return round(statistics.median(samples), 2)


async def measure(trials: int) -> SpawnCost:
    return SpawnCost(
        trials=trials,
        subprocess_median_ms=await median_ms(subprocess_trial, trials),
        in_process_median_ms=await median_ms(in_process_trial, trials),
        python=sys.version.split()[0],
        platform=sys.platform,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=f"python -m {MODULE}")
    parser.add_argument("mode", nargs="?", choices=["measure", "serve"], default="measure")
    parser.add_argument("--trials", type=int, default=20)
    args = parser.parse_args(argv)
    if args.mode == "serve":
        build_server().run("stdio")
        return 0
    sys.stdout.write(msgspec.json.encode(asyncio.run(measure(args.trials))).decode() + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
