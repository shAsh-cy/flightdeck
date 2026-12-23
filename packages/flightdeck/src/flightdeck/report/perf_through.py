"""The round trips of the floors, through Flightdeck (docs/PERF.md).

Both probes start the floor's trivial server and ``flightdeck gateway --task``
hosting one trajectory in record mode (runner/hosted.py), in a throwaway project
whose provider is the floor's stub. The model probe posts the floor's request to
the trajectory's model URL. The tool probe starts ``flightdeck proxy`` joined to
that trajectory in front of the floor's MCP server and calls its tool from the
same SDK client. Gateway, proxy and servers are separate processes, as process
mode runs them.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import httpx
from mcp import Client, StdioServerParameters

from flightdeck.report.errors import ReportError
from flightdeck.report.perf_probes import (
    CHAT_REQUEST,
    ROUND_TRIP_TIMEOUT_S,
    SERVERS_MODULE,
    RoundTrip,
    announced_port,
)
from flightdeck.report.perf_servers import ECHO_TOOL, LOOPBACK

type Launch = Callable[[str], list[str]]
"""Interpreter arguments that run the flightdeck CLI for a role, "gateway" or "proxy"."""

CLI_MODULE: Final[str] = "flightdeck.cli.main"
TASK: Final[str] = "refunds-01"
"""Any task of the suite: the floor's server stands in for its tools, and the clean
plan never faults, so only the task's MCP era matters."""
PROVIDER: Final[str] = "perf-stub"
GATEWAY_STARTUP_S: Final[float] = 120.0
"""The gateway loads the suite and the configuration before it prints its document."""
SALT_LINE: Final[str] = 'salt_file = "~/.config/flightdeck/redaction-salt"'
STUB_PROVIDER: Final[str] = """
[providers.perf-stub]
kind = "openai"
model = "perf"
base_url = "http://{host}:{port}/v1"
concurrency = 64
"""


def run_cli(role: str) -> list[str]:  # noqa: ARG001 - Launch signature
    return ["-m", CLI_MODULE]


def checkout() -> Path:
    """The checkout this package runs from: its flightdeck.toml and fault plans."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "flightdeck.toml").is_file() and (parent / "faultplans").is_dir():
            return parent
    raise ReportError(f"no flightdeck.toml with faultplans/ above {Path(__file__).parent}")


def make_project(scratch: Path, stub_port: int) -> Path:
    """A project under ``scratch`` with the checkout's configuration, the stub as a
    provider and a salt outside the project folder. Returns its flightdeck.toml."""
    source = checkout()
    project = scratch / "project"
    shutil.copytree(source / "faultplans", project / "faultplans")
    text = (source / "flightdeck.toml").read_text(encoding="utf-8")
    if SALT_LINE not in text:
        raise ReportError("flightdeck.toml no longer names the default salt file")
    text = text.replace(SALT_LINE, f'salt_file = "{scratch / "salt"}"')
    config = project / "flightdeck.toml"
    config.write_text(text + STUB_PROVIDER.format(host=LOOPBACK, port=stub_port), encoding="utf-8")
    return config


@dataclass(frozen=True, slots=True)
class Hosted:
    """The trajectory a gateway hosts, from its JSON start-up document."""

    config: Path
    hub: str
    token: str
    model_base_url: str


@asynccontextmanager
async def _process(*argv: str) -> AsyncIterator[asyncio.subprocess.Process]:
    process = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE)
    try:
        yield process
    finally:
        if process.returncode is None:
            process.terminate()
        await process.wait()


async def _document(process: asyncio.subprocess.Process) -> dict[str, str]:
    if process.stdout is None:
        raise ReportError("the gateway has no stdout")
    line = await asyncio.wait_for(process.stdout.readline(), GATEWAY_STARTUP_S)
    try:
        return {key: str(value) for key, value in json.loads(line).items()}
    except ValueError as exc:
        raise ReportError(f"the gateway did not print its start-up document: {line!r}") from exc


@asynccontextmanager
async def hosted(python: str, scratch: Path, launch: Launch = run_cli) -> AsyncIterator[Hosted]:
    """The stub, then a gateway hosting one recording trajectory that calls it."""
    async with AsyncExitStack() as stack:
        stub = await stack.enter_async_context(_process(python, "-m", SERVERS_MODULE, "http"))
        config = make_project(scratch, await announced_port(stub))
        argv = [*launch("gateway"), "--config", str(config), "gateway", "--json", "--task", TASK]
        gateway = await stack.enter_async_context(_process(python, *argv, "--provider", PROVIDER))
        doc = await _document(gateway)
        yield Hosted(config, doc["hub"], doc["token"], doc["model_base_url"])


class ModelThrough:
    """httpx to the stub through the gateway: every model-channel stage in record mode."""

    def __init__(self, python: str, launch: Launch = run_cli) -> None:
        self._python = python
        self._launch = launch

    @asynccontextmanager
    async def session(self) -> AsyncIterator[RoundTrip]:
        with tempfile.TemporaryDirectory(prefix="flightdeck-perf-") as scratch:
            async with (
                hosted(self._python, Path(scratch), self._launch) as trajectory,
                httpx.AsyncClient(
                    base_url=trajectory.model_base_url, trust_env=False, timeout=ROUND_TRIP_TIMEOUT_S
                ) as client,
            ):

                async def call() -> object:
                    response = await client.post("/chat/completions", content=CHAT_REQUEST)
                    return response.raise_for_status()

                yield call


class ToolThrough:
    """The SDK client to the floor's MCP server through ``flightdeck proxy`` joined to
    the hosted trajectory: step tickets from the hub, redaction, the record stage
    appending to the spool, and the fault stage."""

    def __init__(self, python: str, launch: Launch = run_cli) -> None:
        self._python = python
        self._launch = launch

    @asynccontextmanager
    async def session(self) -> AsyncIterator[RoundTrip]:
        with tempfile.TemporaryDirectory(prefix="flightdeck-perf-") as scratch:
            async with hosted(self._python, Path(scratch), self._launch) as trajectory:
                argv = [*self._launch("proxy"), "--config", str(trajectory.config), "proxy"]
                argv += ["--hub", trajectory.hub, "--token", trajectory.token]
                argv += ["--", self._python, "-m", SERVERS_MODULE, "mcp"]
                async with Client(StdioServerParameters(command=self._python, args=argv)) as client:

                    async def call() -> object:
                        return await client.call_tool(ECHO_TOOL, {"text": "ping"})

                    yield call
