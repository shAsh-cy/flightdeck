"""Experiment E6: Flightdeck against mcp-recorder on one catalog session (docs/PRIOR_ART.md).

    uv run python scripts/head_to_head.py --recorder-python PATH --out results/head-to-head.json

PATH is the Python of a separate environment where mcp-recorder is installed; it
is never imported here. Both tools record the same scripted MCP SDK session
against the catalog tool server, then replay it: unchanged, many times, to time
each call from the client's side, and with changed requests, to see what the
client receives. Flightdeck runs in the in-process harness (TrialRunner with a
suite whose agent is the script), because ``flightdeck proxy`` does not yet
record: its session factory is the pass-through one and the standalone gateway
registers no trajectories. mcp-recorder runs as its own processes over HTTP on
127.0.0.1. Every server this script starts is stopped before it exits.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import json
import os
import platform
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Final, cast

from mcp import Client, MCPError, StdioServerParameters
from mcp.client._transport import Transport as SdkTransport
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

from flightdeck.cli import compose
from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.ports import CheckResultLike, FinalStatusLike, SimulatedPolicy, Suite, TaskLike
from flightdeck.redaction import Redactor
from flightdeck.report.machine import describe_machine
from flightdeck.report.perf import current_commit
from flightdeck.report.perf_model import percentile
from flightdeck.report.perf_servers import ECHO_TOOL
from flightdeck.report.perf_servers import mcp_server as echo_server
from flightdeck.runner.harness import Worker, make_workers
from flightdeck.runner.spec import TrialResult, TrialSpec
from flightdeck.runner.trial import TrialRunner
from flightdeck_core.sdk_bridge import ClientTransport, serve
from flightdeck_core.transports import memory_pair
from flightdeck_subjects.contracts import ERA_STATEFUL, FinalStatus
from flightdeck_subjects.seeds import build_seed
from flightdeck_subjects.servers.catalog import build_server
from flightdeck_subjects.suite import SUITE

ROOT: Final = Path(__file__).resolve().parent.parent
TASK: Final = "catalog-01"
LOOPBACK: Final = "127.0.0.1"
SERVER_MODULE: Final = "flightdeck_subjects.servers.catalog"
MATCH_MODES: Final = ("method_params", "sequential", "strict")
SALT: Final = b"head-to-head fixed salt, not a secret"
STARTUP_S: Final = 30.0
STOP_S: Final = 15.0
NS_PER_US: Final = 1000.0

type Args = dict[str, object]


@dataclass(frozen=True, slots=True)
class Call:
    tool: str
    args: Args


SCRIPT: Final = (
    Call("search_products", {"query": "usb-c hub"}),
    Call("search_products", {"query": "usb-c hub", "cursor": "5"}),
    Call("search_products", {"query": "usb-c hub", "cursor": "10"}),
    Call("get_product", {"product_id": "P-002"}),
    Call("get_product", {"product_id": "P-004"}),
    Call("search_products", {"query": "keyboard"}),
    Call("get_product", {"product_id": "P-010"}),
    Call("compare", {"product_ids": ["P-002", "P-004", "P-010"]}),
    Call("save_shortlist", {"product_ids": ["P-004", "P-010"]}),
    Call("get_product", {"product_id": "P-012"}),
)


def _changed_value(script: Sequence[Call]) -> list[Call]:
    return [*script[:5], Call("search_products", {"query": "dock"}), *script[6:]]


def _added_argument(script: Sequence[Call]) -> list[Call]:
    """cursor "0" is the server's default: the live answer is the same, the request is not."""
    return [*script[:5], Call("search_products", {"query": "keyboard", "cursor": "0"}), *script[6:]]


def _reordered(script: Sequence[Call]) -> list[Call]:
    return [*script[:3], script[4], script[3], *script[5:]]


def _repeated(script: Sequence[Call]) -> list[Call]:
    """save_shortlist twice: the live server answers version 2 the second time."""
    return [*script[:9], script[8], *script[9:]]


def _moved(script: Sequence[Call]) -> list[Call]:
    return [*script[:6], *script[7:], script[6]]


CASES: Final[Mapping[str, Callable[[Sequence[Call]], list[Call]]]] = {
    "unchanged": list,
    "a_changed_argument_value": _changed_value,
    "b_added_argument": _added_argument,
    "c_reordered_calls": _reordered,
    "d_call_repeated": _repeated,
    "e_same_request_elsewhere": _moved,
}


@dataclass(frozen=True, slots=True)
class Observed:
    """What the client got for one call. kind: result, error, no_response or not_sent."""

    tool: str
    args: Args
    kind: str
    text: str | None = None
    is_error: bool | None = None
    error: str | None = None
    us: float | None = None


def _text(result: CallToolResult) -> str:
    return "".join(part.text for part in result.content if isinstance(part, TextContent))


async def _one(client: Client, call: Call) -> Observed:
    start = time.perf_counter_ns()
    try:
        result = await client.call_tool(call.tool, call.args)
    except MCPError as exc:
        us = (time.perf_counter_ns() - start) / NS_PER_US
        return Observed(call.tool, call.args, "error", error=f"MCPError {exc.code}: {exc.message}", us=us)
    us = (time.perf_counter_ns() - start) / NS_PER_US
    return Observed(call.tool, call.args, "result", text=_text(result), is_error=result.is_error, us=us)


async def run_calls(client: Client, script: Sequence[Call], log: list[Observed]) -> None:
    """Appends a no_response entry before each call and replaces it with the answer, so a
    session torn down mid-call leaves the call it was waiting on marked."""
    for call in script:
        log.append(Observed(call.tool, call.args, "no_response"))
        log[-1] = await _one(client, call)


@asynccontextmanager
async def mcp_session(target: SdkTransport | StdioServerParameters | str) -> AsyncIterator[Client]:
    """initialize, notifications/initialized and tools/list, as the loop agent's client does."""
    async with Client(target, mode="legacy", cache=None, validate_tool_results=False) as client:
        await client.list_tools()
        yield client


def finish_log(script: Sequence[Call], log: Sequence[Observed]) -> list[Observed]:
    return [*log, *(Observed(c.tool, c.args, "not_sent") for c in script[len(log) :])]


async def scripted_session(
    target: SdkTransport | StdioServerParameters | str, script: Sequence[Call]
) -> tuple[list[Observed], str | None]:
    """The calls' outcomes and, if the session itself failed, why."""
    log: list[Observed] = []
    try:
        async with mcp_session(target) as client:
            await run_calls(client, script, log)
    except Exception as exc:  # noqa: BLE001 - measurement boundary: what the client saw is the result
        return finish_log(script, log), f"{type(exc).__name__}: {exc}"[:300]
    return finish_log(script, log), None


# ---------------------------------------------------------------- processes


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind((LOOPBACK, 0))
        return int(probe.getsockname()[1])


async def wait_for_port(port: int, process: asyncio.subprocess.Process) -> None:
    deadline = time.monotonic() + STARTUP_S
    while time.monotonic() < deadline:
        if process.returncode is not None:
            raise RuntimeError(f"server exited with {process.returncode} before listening")
        with contextlib.suppress(OSError):
            _, writer = await asyncio.open_connection(LOOPBACK, port)
            writer.close()
            await writer.wait_closed()
            return
        await asyncio.sleep(0.05)
    raise RuntimeError(f"nothing listened on {LOOPBACK}:{port} within {STARTUP_S} s")


async def stop(process: asyncio.subprocess.Process) -> None:
    """SIGINT (uvicorn shuts down and the recorder saves), then SIGKILL to the group."""
    if process.returncode is None:
        process.send_signal(signal.SIGINT)
        try:
            await asyncio.wait_for(process.wait(), STOP_S)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            await process.wait()


@asynccontextmanager
async def http_server(argv: Sequence[str], port: int) -> AsyncIterator[asyncio.subprocess.Process]:
    process = await asyncio.create_subprocess_exec(
        *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, start_new_session=True
    )
    try:
        await wait_for_port(port, process)
        yield process
    finally:
        await stop(process)


# The recorder's CLI binds 0.0.0.0 (cli.py, record and replay call uvicorn.run with
# host="0.0.0.0"). These launchers build the same apps with the same functions the CLI
# calls and bind 127.0.0.1. Its proxy apps pass on_startup/on_shutdown to Starlette,
# which Starlette 1.x no longer accepts; the shim maps them onto a lifespan and
# changes nothing else.
RECORD_LAUNCHER: Final = """
import contextlib, sys, uvicorn
from pathlib import Path
import starlette.applications
import mcp_recorder.proxy
from mcp_recorder._types import Cassette, CassetteMetadata
from mcp_recorder.cli import _save_cassette
from mcp_recorder.transport import StdioTransport

class LifespanShim(starlette.applications.Starlette):
    def __init__(self, *args, on_startup=(), on_shutdown=(), **kwargs):
        @contextlib.asynccontextmanager
        async def lifespan(app):
            for hook in on_startup:
                await hook()
            try:
                yield
            finally:
                for hook in on_shutdown:
                    await hook()
        super().__init__(*args, lifespan=lifespan, **kwargs)

mcp_recorder.proxy.Starlette = LifespanShim
port, out, command = int(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:]
metadata = CassetteMetadata(server_url="stdio://" + " ".join(command), transport_type="stdio")
cassette = Cassette(metadata=metadata)
app = mcp_recorder.proxy.create_proxy_app(
    cassette=cassette, transport=StdioTransport(command=command[0], args=command[1:])
)
try:
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
finally:
    _save_cassette(cassette, out, redact_server_url=True)
"""

REPLAY_LAUNCHER: Final = """
import json, sys, uvicorn
from pathlib import Path
from mcp_recorder._utils import load_cassette
from mcp_recorder.matcher import create_matcher
from mcp_recorder.replayer import create_replay_app

port, path, mode = int(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
cassette = load_cassette(path)
matcher = create_matcher(mode, cassette.interactions)
app = create_replay_app(cassette, matcher)
try:
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
finally:
    print(json.dumps({"all_consumed": matcher.all_consumed, "matched": matcher._matched_count,
                      "recorded": matcher._total, "unmatched": len(matcher.unmatched_requests)}))
"""

HTTP_FLOOR_SERVER: Final = """
import sys
from pathlib import Path
from flightdeck.report.perf_servers import mcp_server
from flightdeck_subjects.servers.catalog import build_server
kind, state, port = sys.argv[1], sys.argv[2], int(sys.argv[3])
server = build_server(Path(state)) if kind == "catalog" else mcp_server()
server.run("streamable-http", host="127.0.0.1", port=port)
"""


def catalog_command(state: Path) -> list[str]:
    return [sys.executable, "-m", SERVER_MODULE, "--state", str(state)]


def seeded(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    build_seed(TASK, path)
    return path


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def shortlist_rows(state: Path) -> int:
    with contextlib.closing(sqlite3.connect(state)) as conn:
        return int(conn.execute("SELECT count(*) FROM shortlist").fetchone()[0])


# ---------------------------------------------------------------- mcp-recorder


@dataclass(frozen=True, slots=True)
class Recorder:
    python: str
    work: Path

    @property
    def cassette(self) -> Path:
        return self.work / "recorder" / "cassette.json"

    @property
    def state(self) -> Path:
        return self.work / "recorder" / "catalog.sqlite"

    async def record(self, script: Sequence[Call]) -> list[Observed]:
        port = free_port()
        argv = [self.python, "-I", "-c", RECORD_LAUNCHER, str(port), str(self.cassette)]
        async with http_server([*argv, *catalog_command(seeded(self.state))], port):
            log, failure = await scripted_session(f"http://{LOOPBACK}:{port}/mcp", script)
        if failure is not None or not self.cassette.is_file():
            raise RuntimeError(f"mcp-recorder did not record the session: {failure}")
        return log

    async def replay(self, script: Sequence[Call], mode: str) -> tuple[list[Observed], str | None, object]:
        """The calls, the session failure if any, and the matcher's own summary at shutdown."""
        port = free_port()
        argv = [self.python, "-I", "-c", REPLAY_LAUNCHER, str(port), str(self.cassette), mode]
        async with http_server(argv, port) as process:
            log, failure = await scripted_session(f"http://{LOOPBACK}:{port}/mcp", script)
            await stop(process)
            out = await process.stdout.read() if process.stdout is not None else b""
        lines = out.decode().strip().splitlines()
        return log, failure, json.loads(lines[-1]) if lines else None


# ---------------------------------------------------------------- Flightdeck


class ScriptedSuite:
    """The subject suite with the script as its agent. Everything else is the real suite."""

    def __init__(self) -> None:
        self.script: Sequence[Call] = SCRIPT
        self.log: list[Observed] = []
        self.failure: str | None = None

    def tasks(self) -> Sequence[TaskLike]:
        return SUITE.tasks()

    def seed_state(self, task_id: str, dest: Path) -> None:
        SUITE.seed_state(task_id, dest)

    def check(self, task_id: str, state: Path, final: FinalStatusLike) -> CheckResultLike:
        return SUITE.check(task_id, state, cast(FinalStatus, final))

    def tool_server(self, subject: str, state: Path) -> object:
        return SUITE.tool_server(subject, state)

    def tool_server_command(self, subject: str, state: Path) -> list[str]:
        return SUITE.tool_server_command(subject, state)

    def simulated_policy(self) -> SimulatedPolicy:
        return SUITE.simulated_policy()

    async def run_agent(
        self,
        agent: str,  # noqa: ARG002 - the Suite protocol fixes the signature
        task_id: str,  # noqa: ARG002 - the Suite protocol fixes the signature
        *,
        model_base_url: str,  # noqa: ARG002 - the script never calls a model
        model: str,  # noqa: ARG002 - the script never calls a model
        http_transport: object,  # noqa: ARG002 - the script never calls a model
        mcp_transport: object,
        sleep: Callable[[float], Awaitable[None]],  # noqa: ARG002 - the script never waits
    ) -> FinalStatusLike:
        self.log = []
        async with mcp_session(cast(SdkTransport, mcp_transport)) as client:
            await run_calls(client, self.script, self.log)
        return FinalStatus(status="done", summary="")


@dataclass(slots=True)
class Flightdeck:
    work: Path
    suite: ScriptedSuite = field(default_factory=ScriptedSuite)
    runner: TrialRunner | None = None
    worker: Worker | None = None
    trials: int = 0
    replays: list[tuple[int, int]] = field(default_factory=list)
    """(tool forwards, shortlist rows after) for every replay trial."""

    def build(self) -> None:
        config = compose.load_config(ROOT / "flightdeck.toml")
        root = self.work / "flightdeck"
        paths = compose.Paths(
            base=root,
            cassettes=root / "cassettes",
            results=root / "results",
            site_data=root / "site",
            fault_plans=ROOT / "faultplans",
            local=root / "local",
        )
        suite = cast(Suite, self.suite)
        chosen = compose.provider_config(config, "simulated", None)
        providers = compose.SimulatedProviders(suite, "simulated", chosen)
        parts = compose.harness_parts(paths, Redactor.from_config(config.redaction, SALT), providers)
        cassettes = compose.cassette_store(paths.cassettes)
        self.runner = TrialRunner(parts, suite, cassettes, compose.manifest_info())
        self.worker = make_workers(1, paths.workers, suite)[0]

    def spec(self, mode: Mode) -> TrialSpec:
        self.trials += 1
        return TrialSpec(
            run_id=f"h2h-{self.trials}",
            corpus="h2h",
            agent="script",
            agent_id="script@h2h",
            provider="simulated",
            model="simulated-v1",
            simulated=True,
            subject="catalog",
            task=TASK,
            era=ERA_STATEFUL,
            fault_plan="clean",
            seed=1,
            trial=0,
            mode=mode,
        )

    async def run(self, mode: Mode, script: Sequence[Call]) -> tuple[TrialResult, list[Observed], int]:
        """The trial, what the client saw, and shortlist rows in the state file afterwards."""
        if self.runner is None or self.worker is None:
            raise RuntimeError("build() first")
        self.suite.script = script
        result = await self.runner.run(self.spec(mode), self.worker)
        rows = shortlist_rows(self.worker.state_path("catalog"))
        if mode is Mode.REPLAY:
            self.replays.append((result.tool_forwards, rows))
        return result, finish_log(script, self.suite.log), rows


# ---------------------------------------------------------------- floors


async def memory_target(server: MCPServer) -> tuple[ClientTransport, asyncio.Task[None]]:
    client_end, server_end = memory_pair()
    task = asyncio.create_task(serve(server, server_end))
    return ClientTransport(client_end), task


async def live_expected(work: Path, script: Sequence[Call]) -> list[Observed]:
    """What the live server answers to ``script`` from a fresh seed: the reference."""
    target, task = await memory_target(build_server(seeded(work / "expected" / "catalog.sqlite")))
    log, failure = await scripted_session(target, script)
    await task
    if failure is not None:
        raise RuntimeError(f"the live server failed the script: {failure}")
    return log


async def repeated_session(
    target: SdkTransport | StdioServerParameters | str, script: Sequence[Call], repeats: int, warmup: int
) -> list[Observed]:
    """One live session, the script ``warmup`` times untimed then ``repeats`` times."""
    log: list[Observed] = []
    async with mcp_session(target) as client:
        await run_calls(client, list(script) * warmup, [])
        await run_calls(client, list(script) * repeats, log)
    return log


@dataclass(frozen=True, slots=True)
class FloorServer:
    """One server for the floors: the catalog on a seeded state file, or the perf echo server."""

    name: str
    script: Sequence[Call]
    build: Callable[[], MCPServer]
    stdio: list[str]
    http: Callable[[int], list[str]]


def floor_servers(work: Path) -> list[FloorServer]:
    states = {kind: seeded(work / "floor" / f"{kind}.sqlite") for kind in ("memory", "stdio", "http")}
    echo = [Call(ECHO_TOOL, {"text": "ping"})] * len(SCRIPT)
    return [
        FloorServer(
            "live",
            SCRIPT,
            lambda: build_server(states["memory"]),
            catalog_command(states["stdio"]),
            lambda port: [sys.executable, "-c", HTTP_FLOOR_SERVER, "catalog", str(states["http"]), str(port)],
        ),
        FloorServer(
            "echo",
            echo,
            echo_server,
            [sys.executable, "-m", "flightdeck.report.perf_servers", "mcp"],
            lambda port: [sys.executable, "-c", HTTP_FLOOR_SERVER, "echo", "-", str(port)],
        ),
    ]


async def floors(work: Path, repeats: int, warmup: int) -> dict[str, list[Observed]]:
    out: dict[str, list[Observed]] = {}
    for server in floor_servers(work):
        target, task = await memory_target(server.build())
        out[f"floor_memory_{server.name}"] = await repeated_session(target, server.script, repeats, warmup)
        await task
        stdio = StdioServerParameters(command=server.stdio[0], args=server.stdio[1:])
        out[f"floor_stdio_{server.name}"] = await repeated_session(stdio, server.script, repeats, warmup)
        port = free_port()
        async with http_server(server.http(port), port):
            url = f"http://{LOOPBACK}:{port}/mcp"
            out[f"floor_http_{server.name}"] = await repeated_session(url, server.script, repeats, warmup)
    return out


# ---------------------------------------------------------------- timing


def summary(samples: Sequence[float]) -> dict[str, float | int]:
    return {
        "p50_us": round(percentile(samples, 0.50), 1),
        "p99_us": round(percentile(samples, 0.99), 1),
        "n": len(samples),
    }


def per_tool(log: Sequence[Observed]) -> dict[str, dict[str, float | int]]:
    """p50, p99 and n per tool and over all calls. Only answered calls are timed."""
    timed = [(entry.tool, entry.us) for entry in log if entry.kind == "result" and entry.us is not None]
    by_tool: dict[str, list[float]] = {"all": [us for _, us in timed]}
    for tool, us in timed:
        by_tool.setdefault(tool, []).append(us)
    return {tool: summary(samples) for tool, samples in sorted(by_tool.items())}


def require_clean(name: str, log: Sequence[Observed], expected_calls: int) -> None:
    answered = sum(1 for entry in log if entry.kind == "result" and not entry.is_error)
    if answered != expected_calls:
        raise RuntimeError(f"{name}: {answered} of {expected_calls} calls answered without error")


async def recorder_timings(recorder: Recorder, sessions: int, warmup: int) -> list[Observed]:
    """A fresh replay server per session: the matcher consumes what it serves."""
    log: list[Observed] = []
    for index in range(warmup + sessions):
        calls, failure, _ = await recorder.replay(SCRIPT, "method_params")
        if failure is not None:
            raise RuntimeError(f"mcp-recorder replay session failed: {failure}")
        if index >= warmup:
            log.extend(calls)
    return log


async def flightdeck_timings(flightdeck: Flightdeck, sessions: int, warmup: int) -> list[Observed]:
    log: list[Observed] = []
    for index in range(warmup + sessions):
        result, calls, _ = await flightdeck.run(Mode.REPLAY, SCRIPT)
        if not result.matched:
            raise RuntimeError(f"Flightdeck replay did not match: {result.outcome.error}")
        if index >= warmup:
            log.extend(calls)
    return log


# ---------------------------------------------------------------- changed requests


def classify(seen: Observed, live: Observed) -> str:
    if seen.kind != "result":
        return seen.kind
    same = (seen.text, seen.is_error) == (live.text, live.is_error)
    return "served_live_answer" if same else "served_other_answer"


def case_outcome(kinds: Sequence[str]) -> str:
    """The worst thing the client met. served_other_answer is silent: nothing tells the client."""
    if "served_other_answer" in kinds:
        return "silent_wrong_answer"
    if "error" in kinds:
        return "error"
    if "no_response" in kinds:
        return "session_torn_down"
    return "served_live_answers"


def describe_calls(log: Sequence[Observed], live: Sequence[Observed]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for seen, reference in zip(log, live, strict=True):
        row: dict[str, object] = {
            "tool": seen.tool,
            "args": seen.args,
            "client_saw": classify(seen, reference),
        }
        if seen.kind == "result" and row["client_saw"] == "served_other_answer":
            row["served_text"] = (seen.text or "")[:160]
            row["live_text"] = (reference.text or "")[:160]
        if seen.error is not None:
            row["error"] = seen.error
        rows.append(row)
    return rows


def matrix_row(
    tool: str, mode: str, case: str, log: Sequence[Observed], live: Sequence[Observed]
) -> dict[str, object]:
    calls = describe_calls(log, live)
    kinds = [str(call["client_saw"]) for call in calls]
    differing = [index for index, call in enumerate(calls) if call["client_saw"] != "served_live_answer"]
    return {
        "tool": tool,
        "mode": mode,
        "case": case,
        "outcome": case_outcome(kinds),
        "calls_answered_as_live": kinds.count("served_live_answer"),
        "calls": len(calls),
        "first_difference": calls[differing[0]] | {"index": differing[0]} if differing else None,
        "per_call": calls,
    }


async def recorder_matrix(
    recorder: Recorder, expected: Mapping[str, list[Observed]]
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for mode in MATCH_MODES:
        for case, change in CASES.items():
            log, failure, matcher = await recorder.replay(change(SCRIPT), mode)
            row = matrix_row("mcp-recorder", mode, case, log, expected[case])
            row["session_failure"] = failure
            row["replay_server_report"] = matcher
            rows.append(row)
    return rows


async def flightdeck_matrix(
    flightdeck: Flightdeck, expected: Mapping[str, list[Observed]]
) -> list[dict[str, object]]:
    """trial_verdict is the recorded outcome when the replay matched; the script does not do
    the task, so the checker failed the recording. A mismatch makes it diverged."""
    rows: list[dict[str, object]] = []
    for case, change in CASES.items():
        result, log, shortlist = await flightdeck.run(Mode.REPLAY, change(SCRIPT))
        row = matrix_row("flightdeck", "replay", case, log, expected[case])
        row["trial_verdict"] = result.outcome.verdict.value
        row["trial_error"] = result.outcome.error
        row["matched"] = result.matched
        row["tool_forwards"] = result.tool_forwards
        row["shortlist_rows_after"] = shortlist
        rows.append(row)
    return rows


# ---------------------------------------------------------------- report


def recorder_versions(python: str) -> dict[str, object]:
    code = (
        "import importlib.metadata as m, json, platform\n"
        "def v(d):\n"
        "    try:\n        return m.version(d)\n"
        "    except m.PackageNotFoundError:\n        return None\n"
        "names = ['mcp-recorder', 'mcp', 'starlette', 'uvicorn', 'httpx', 'pydantic']\n"
        "print(json.dumps({'python': platform.python_version(), **{n: v(n) for n in names}}))\n"
    )
    done = subprocess.run([python, "-I", "-c", code], capture_output=True, text=True, check=True)
    return cast(dict[str, object], json.loads(done.stdout))


def flightdeck_versions() -> dict[str, object]:
    names = ("flightdeck", "flightdeck-core", "flightdeck-subjects", "mcp", "mcp-types")
    return {"python": platform.python_version(), **{name: metadata.version(name) for name in names}}


@dataclass(slots=True)
class Results:
    timings: dict[str, object] = field(default_factory=dict)
    matrix: list[dict[str, object]] = field(default_factory=list)
    side_effects: dict[str, object] = field(default_factory=dict)


async def measure(args: argparse.Namespace, work: Path) -> Results:
    results = Results()
    recorder = Recorder(str(args.recorder_python), work)
    flightdeck = Flightdeck(work)
    flightdeck.build()
    expected = {case: await live_expected(work, change(SCRIPT)) for case, change in CASES.items()}
    recorded = await recorder.record(SCRIPT)
    require_clean("mcp-recorder record", recorded, len(SCRIPT))
    record_trial, fd_recorded, _ = await flightdeck.run(Mode.RECORD, SCRIPT)
    require_clean("Flightdeck record", fd_recorded, len(SCRIPT))
    state_after_record = digest(recorder.state)
    rec_log = await recorder_timings(recorder, args.sessions, args.warmup)
    fd_log = await flightdeck_timings(flightdeck, args.sessions, args.warmup)
    for name, log in (("mcp_recorder_replay_http", rec_log), ("flightdeck_replay_in_process", fd_log)):
        require_clean(name, log, len(SCRIPT) * args.sessions)
        results.timings[name] = per_tool(log)
    for name, log in (await floors(work, args.sessions, args.warmup)).items():
        require_clean(name, log, len(SCRIPT) * args.sessions)
        results.timings[name] = per_tool(log)
    results.matrix = await recorder_matrix(recorder, expected)
    results.matrix.extend(await flightdeck_matrix(flightdeck, expected))
    results.side_effects = side_effects(recorder, state_after_record, record_trial, flightdeck)
    return results


def side_effects(
    recorder: Recorder, state_after_record: str, record_trial: TrialResult, flightdeck: Flightdeck
) -> dict[str, object]:
    unchanged = digest(recorder.state) == state_after_record
    return {
        "mcp_recorder": {
            "replay_processes_given_a_target": False,
            "state_file_unchanged_by_all_replays": unchanged,
            "replay_sessions": "every timing session and every matrix row",
        },
        "flightdeck": {
            "record_tool_forwards": record_trial.tool_forwards,
            "replay_trials": len(flightdeck.replays),
            "replay_tool_forwards_total": sum(forwards for forwards, _ in flightdeck.replays),
            "replay_trials_with_shortlist_rows_after": sum(1 for _, rows in flightdeck.replays if rows),
            "note": "tool_forwards counts requests that reached the tool server; the runner reseeds "
            "the state file before each trial, so a shortlist row after a replay would mean "
            "save_shortlist reached the server",
        },
    }


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--recorder-python", type=Path, required=True, help="Python with mcp-recorder")
    parser.add_argument("--out", type=Path, required=True, help="where to write the JSON results")
    parser.add_argument("--sessions", type=int, default=100, help="timed sessions of 10 calls per tool")
    parser.add_argument("--warmup", type=int, default=3, help="untimed sessions first")
    return parser.parse_args(argv)


def report(args: argparse.Namespace, results: Results, load: Mapping[str, object]) -> dict[str, object]:
    # The recorder's environment lives in a machine-local temporary folder; its path is
    # not part of the method, so the command names it by role.
    command = (
        "uv run python scripts/head_to_head.py --recorder-python <mcp-recorder venv>/bin/python "
        f"--out {args.out.as_posix()} --sessions {args.sessions} --warmup {args.warmup}"
    )
    return {
        "experiment": "E6",
        "command": command,
        "commit": current_commit(ROOT),
        "machine": describe_machine(),
        "load_average_1_5_15": load,
        "versions": {
            "flightdeck_env": flightdeck_versions(),
            "recorder_env": recorder_versions(str(args.recorder_python)),
        },
        "session": session_description(),
        "method": METHOD,
        "timings_us": results.timings,
        "changed_request_matrix": results.matrix,
        "side_effects": results.side_effects,
    }


def session_description() -> dict[str, object]:
    return {
        "server": f"python -m {SERVER_MODULE} --state <seed of {TASK}>, written by "
        "flightdeck_subjects.seeds.build_seed",
        "client": "mcp.Client(mode='legacy', cache=None, validate_tool_results=False): initialize, "
        "notifications/initialized, tools/list, then the calls below",
        "calls": [{"tool": call.tool, "args": call.args} for call in SCRIPT],
        "cases": {
            case: [{"tool": c.tool, "args": c.args} for c in change(SCRIPT)] for case, change in CASES.items()
        },
    }


METHOD: Final = {
    "mcp_recorder_replay_http": "SDK client over Streamable HTTP to the recorder's replay app "
    "(create_replay_app, match method_params) on 127.0.0.1; one fresh replay process per session",
    "flightdeck_replay_in_process": "SDK client over Flightdeck's in-process harness (TrialRunner, "
    "mode replay): memory transports, the tool pipeline with redaction, cassette stage and fault "
    "stage; one trial per session",
    "floor_memory_live": "SDK client to the live catalog server over one in-memory transport pair "
    "(flightdeck_core.sdk_bridge), no Flightdeck stages; one long session",
    "floor_stdio_live": "SDK client to the live catalog server subprocess over stdio; one long session",
    "floor_http_live": "SDK client to the live catalog server served over Streamable HTTP by the MCP "
    "SDK (MCPServer.run('streamable-http')) on 127.0.0.1; one long session",
    "floor_*_echo": "the same three transports to the perf harness's echo server "
    "(flightdeck.report.perf_servers.mcp_server), which does no work: the transport floor alone. "
    "Every catalog tools/call writes its state file (the virtual clock advances), so the live "
    "floors include that write",
    "sessions": "timed sessions are counted after the untimed warmup sessions; a live floor runs "
    "the script warmup + sessions times in one MCP session",
    "timing": "time.perf_counter_ns around each client.call_tool; p50 and p99 are nearest rank "
    "(flightdeck.report.perf_model.percentile)",
    "recorder_launch": "the recorder's CLI binds 0.0.0.0, so the script runs the same app factories on "
    "127.0.0.1; recording needs a shim that maps on_startup/on_shutdown onto a Starlette lifespan",
}


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    before = os.getloadavg()
    with tempfile.TemporaryDirectory(prefix="h2h-") as tmp:
        results = asyncio.run(measure(args, Path(tmp)))
    load = {"before": [round(x, 2) for x in before], "after": [round(x, 2) for x in os.getloadavg()]}
    document = report(args, results, load)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    sys.stdout.write(json.dumps(document["timings_us"], indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
