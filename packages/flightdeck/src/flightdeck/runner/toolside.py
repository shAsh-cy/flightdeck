"""Process mode on the stdio proxy's side (docs/ADR/0003-execution-modes.md).

``flightdeck proxy --hub URL --token T -- <server>`` joins a trajectory hosted by
``flightdeck gateway`` (runner/hosted.py) and runs the tool channel's pipeline in
its own process: redaction, policy, cassette and faults, as in the in-process
harness. Step tickets come from the gateway's coordinator, so both channels share
one step order; recorded steps go to the trajectory's spool file, which the
gateway's writer merges into one hash chain when the trajectory finishes.

In strict replay the pipeline's upstream is the cassette's replay upstream, so no
request reaches the tool server; the steps served are still written to the spool
so the gateway can compare the whole replayed trajectory with the recording.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from flightdeck.canonical.clock import VirtualClock
from flightdeck.cassette.stages import draft_for
from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.errors import ConfigError, FlightdeckError, ReplayDivergenceError
from flightdeck.contracts.ports import (
    CassetteStageFactory,
    DraftSpool,
    FaultScheduleFactory,
    HubInfo,
    ManifestBuilder,
    StepDraft,
    TrajectoryReader,
)
from flightdeck.proxy.http_main import HttpSessionFactory
from flightdeck.proxy.relay import DRAIN_TIMEOUT_S, HubContext, ServerTransport
from flightdeck.proxy.relay import ProxySession as RelayProxySession
from flightdeck.proxy.relay import ProxySessionFactory as RelaySessionFactory
from flightdeck.runner.observe import describe
from flightdeck.runner.ports import (
    FaultStageFactory,
    PipelineFactory,
    PlanSource,
    ProxyLoop,
    ProxySessionFactory,
    PumpedUpstream,
    RendererFactory,
    TrajectorySessionFactory,
    TransportUpstreamFactory,
)
from flightdeck.runner.trial import ChannelExchanger, replayed_time, session_builds_contexts
from flightdeck_core.types import (
    Channel,
    Context,
    ContextFactory,
    Decision,
    Era,
    Exchanger,
    Frame,
    FrameKind,
    Interceptor,
    Redactor,
    Respond,
    Transport,
    Upstream,
)

__all__ = [
    "ReportingExchanger",
    "SpoolWriter",
    "TappedReplay",
    "ToolSideParts",
    "ToolSideSession",
    "http_tool_sessions",
    "report_failure",
    "tool_pipeline",
    "tool_sessions",
]

_log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolSideParts:
    """The adapters the proxy's tool pipeline is built from (cli/commands.py wires them)."""

    pipeline: PipelineFactory
    transport_upstream: TransportUpstreamFactory
    proxy: ProxySessionFactory
    session: TrajectorySessionFactory
    noop_policy: Interceptor
    cassette_stage: CassetteStageFactory
    replay_upstream: Callable[[], Upstream]
    fault_stage: FaultStageFactory
    schedule: FaultScheduleFactory
    tool_renderer: RendererFactory
    redactor: Redactor
    plans: PlanSource
    spool: Callable[[Path], DraftSpool]
    reader_at: Callable[[Path], TrajectoryReader]
    """The recording in a cassette directory."""
    era_of_task: Callable[[str], Era]
    """The MCP era of a task; the hub does not say which era the tool channel speaks."""


class SpoolWriter:
    """A TrajectoryWriter that only appends: this process does not own the cassette,
    the gateway's writer merges the spool and finishes it."""

    __slots__ = ("_spool",)

    def __init__(self, spool: DraftSpool) -> None:
        self._spool = spool

    def append(self, draft: StepDraft) -> None:
        self._spool.append(draft)

    def add_spool(self, path: Path) -> None:
        raise ConfigError(f"the proxy's spool writer cannot merge {path}")

    def finish(self, build_manifest: ManifestBuilder) -> Path:  # noqa: ARG002 - TrajectoryWriter protocol
        raise ConfigError("the gateway finishes process-mode cassettes, not the proxy")


class TappedReplay:
    """A replay cassette stage that also writes every step it serves (and every
    notification it lets through) to the spool, so the gateway sees the whole
    replayed trajectory."""

    __slots__ = ("_inner", "_writer")

    def __init__(self, inner: Interceptor, writer: SpoolWriter) -> None:
        self._inner = inner
        self._writer = writer

    async def on_request(self, ctx: Context, frame: Frame) -> Decision:
        decision = await self._inner.on_request(ctx, frame)
        if frame.kind is not FrameKind.REQUEST:
            self._writer.append(draft_for(ctx, frame, None))
        elif isinstance(decision, Respond):
            self._writer.append(draft_for(ctx, frame, decision.frame))
        return decision

    async def on_response(self, ctx: Context, request: Frame, response: Frame) -> Frame:
        return await self._inner.on_response(ctx, request, response)


def tool_pipeline(parts: ToolSideParts, info: HubInfo, upstream: Upstream) -> Exchanger:
    """The joined trajectory's tool pipeline: policy, cassette and faults, ending in
    ``upstream`` when recording and in the cassette's replay upstream when replaying."""
    clock = VirtualClock()
    plan = parts.plans.load(_plan_id(info))
    if plan.plan_hash != info.plan_hash:
        raise ConfigError(f"fault plan {_plan_id(info)!r} here differs from the gateway's")
    schedule = parts.schedule(
        plan.plan, plan.plan_hash, seed=info.seed, subject=info.subject, task=info.task, trial=info.trial
    )
    faults = parts.fault_stage(schedule, clock, Channel.TOOL, frozenset(info.eligible))
    writer = SpoolWriter(parts.spool(Path(info.spool_path)))
    forward = upstream
    if info.mode is Mode.RECORD:
        cassette = parts.cassette_stage(Mode.RECORD, writer, None)
    elif info.mode is Mode.REPLAY:
        reader = parts.reader_at(Path(info.cassette_dir))
        replay = parts.cassette_stage(Mode.REPLAY, None, reader, on_served=replayed_time(clock))
        cassette, forward = TappedReplay(replay, writer), parts.replay_upstream()
    else:
        raise ConfigError(f"process mode records or replays, not {info.mode.value!r}")
    stages = (("policy", parts.noop_policy), ("cassette", cassette), ("faults", faults))
    return parts.pipeline(stages, parts.redactor, forward, parts.tool_renderer(clock))


def _trajectory_link(parts: ToolSideParts, hub: HubContext, upstream: Upstream) -> ChannelExchanger:
    info = hub.info
    exchanger = tool_pipeline(parts, info, upstream)
    session = parts.session(info.run_id, info.task, info.trial, hub.coordinator, {Channel.TOOL: exchanger})
    return ChannelExchanger(session, Channel.TOOL, parts.era_of_task(info.task))


async def report_failure(hub: HubContext, failure: BaseException) -> None:
    """Tell the gateway about an infrastructure failure, unless it is a divergence: the
    gateway finds those itself when it compares the replayed steps with the recording."""
    leaf = _leaf(failure)
    if isinstance(leaf, ReplayDivergenceError) or hub.incidents is None:
        return
    message = f"tool server: {describe(leaf)}"
    _log.error("tool channel failed: %s", message)
    with contextlib.suppress(FlightdeckError):
        await hub.incidents.report(message)


class ToolSideSession:
    """Implements flightdeck.proxy.relay.ProxySession with the tool pipeline."""

    __slots__ = ("_hub", "_parts")

    def __init__(self, parts: ToolSideParts, hub: HubContext) -> None:
        self._parts = parts
        self._hub = hub

    async def run(self, client: Transport, server: ServerTransport) -> None:
        upstream = self._parts.transport_upstream(server, client)
        link = _trajectory_link(self._parts, self._hub, upstream)
        agent = _HangUpWatch(client)
        loop = self._parts.proxy(agent, link, session_builds_contexts)
        try:
            await _pump(loop, agent.hung_up, upstream, server)
        except* Exception as failures:
            await report_failure(self._hub, failures.exceptions[0])
            raise


class ReportingExchanger:
    """The HTTP proxy's view of the trajectory: every exchange through the session, and
    infrastructure failures reported to the gateway before they reach the listener,
    which answers the client with an error and keeps serving."""

    __slots__ = ("_hub", "_link")

    def __init__(self, link: Exchanger, hub: HubContext) -> None:
        self._link = link
        self._hub = hub

    async def exchange(self, request: Frame, context_for: ContextFactory) -> Frame | None:
        try:
            return await self._link.exchange(request, context_for)
        except Exception as failure:
            await report_failure(self._hub, failure)
            raise


def _plan_id(info: HubInfo) -> str:
    if info.fault_plan_path is None:
        raise ConfigError("the hub named no fault plan")
    return Path(info.fault_plan_path).stem


def _leaf(failure: BaseException) -> BaseException:
    while isinstance(failure, BaseExceptionGroup) and failure.exceptions:
        failure = failure.exceptions[0]
    return failure


class _HangUpWatch:
    """The agent's side of the stdio, noting when the agent hangs up."""

    __slots__ = ("_inner", "hung_up")

    def __init__(self, inner: Transport) -> None:
        self._inner = inner
        self.hung_up = asyncio.Event()

    async def read_message(self) -> bytes | None:
        message = await self._inner.read_message()
        if message is None:
            self.hung_up.set()
        return message

    async def write_message(self, message: bytes) -> None:
        await self._inner.write_message(message)

    async def aclose(self) -> None:
        await self._inner.aclose()


async def _pump(
    loop: ProxyLoop, hung_up: asyncio.Event, upstream: PumpedUpstream, server: ServerTransport
) -> None:
    """Run the agent-side loop and the server-side reader until the agent hangs up,
    then close the server's input and give it DRAIN_TIMEOUT_S to finish talking."""
    reader = asyncio.create_task(upstream.run())
    try:
        await _run_until_abandoned(asyncio.create_task(loop.run()), hung_up)
    finally:
        await server.close_write()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(reader, DRAIN_TIMEOUT_S)


async def _run_until_abandoned(pumping: asyncio.Task[None], hung_up: asyncio.Event) -> None:
    """Wait for the loop. Once the agent has hung up, calls still in flight get
    DRAIN_TIMEOUT_S: nobody is left to read their answers, and a tool server that
    never answers must not keep the proxy alive."""
    waiting = asyncio.create_task(hung_up.wait())
    try:
        await asyncio.wait({pumping, waiting}, return_when=asyncio.FIRST_COMPLETED)
        if not pumping.done():
            await asyncio.wait({pumping}, timeout=DRAIN_TIMEOUT_S)
    finally:
        waiting.cancel()
        if not pumping.done():
            pumping.cancel()
            _log.warning("the agent hung up with tool calls in flight; they were abandoned")
            await asyncio.gather(pumping, return_exceptions=True)
    if not pumping.cancelled():
        pumping.result()


def http_tool_sessions(parts: Callable[[], ToolSideParts]) -> HttpSessionFactory:
    """The Streamable HTTP proxy's session factory. ``parts`` is called once, when the
    proxy has joined the trajectory."""

    def factory(hub: HubContext, upstream: Upstream, /) -> Exchanger:
        return ReportingExchanger(_trajectory_link(parts(), hub, upstream), hub)

    return factory


def tool_sessions(parts: Callable[[], ToolSideParts]) -> RelaySessionFactory:
    """The proxy's session factory. ``parts`` is called once per trajectory, when the
    proxy has joined it, so a proxy that never joins builds nothing."""

    def factory(hub: HubContext) -> RelayProxySession:
        return ToolSideSession(parts(), hub)

    return factory
