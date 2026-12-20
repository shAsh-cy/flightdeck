"""Seams for the parts of a trial that other packages build.

The runner depends only on these Protocols and on flightdeck.contracts.ports.
The real adapters (flightdeck_core's pipeline, transports and SDK bridge, the
cassette stages, the trajectory session, fault stages, the gateway app and
providers) are constructed in flightdeck/cli/compose.py and handed in as one
``HarnessParts`` value, so the runner never imports them.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from starlette.types import ASGIApp

from flightdeck.contracts.faultplan import FaultPlan
from flightdeck.contracts.ports import (
    CassetteStageFactory,
    Clock,
    FaultSchedule,
    FaultScheduleFactory,
    Provider,
    TrajectoryCoordinator,
)
from flightdeck.faults.stage import ServedExchange
from flightdeck.runner.observe import TrialIncidents
from flightdeck_core.types import (
    Channel,
    ContextFactory,
    Era,
    Exchanger,
    FaultRenderer,
    Frame,
    InjectedFault,
    Interceptor,
    Redactor,
    Transport,
    Upstream,
)


class PipelineFactory(Protocol):
    """flightdeck_core.pipeline.Pipeline: stages in slot order after redaction."""

    def __call__(
        self,
        stages: Sequence[tuple[str, Interceptor]],
        redactor: Redactor,
        upstream: Upstream,
        renderer: FaultRenderer,
    ) -> Exchanger: ...


class TransportPairFactory(Protocol):
    """flightdeck_core.transport.memory_pair: two connected in-memory byte transports."""

    def __call__(self) -> tuple[Transport, Transport]: ...


class PumpedUpstream(Upstream, Protocol):
    """An upstream whose ``run`` must be running for responses to arrive."""

    async def run(self) -> None: ...


class RendererFactory(Protocol):
    """flightdeck.faults.ToolFaultRenderer or ModelFaultRenderer: built per trial on its clock,
    so rendered delays and timestamps follow the trial's virtual time."""

    def __call__(self, clock: Clock) -> FaultRenderer: ...


class TransportUpstreamFactory(Protocol):
    """flightdeck_core.proxy.TransportUpstream(server, client): forwards requests to the
    server and passes server-initiated messages to the client."""

    def __call__(self, server: Transport, client: Transport) -> PumpedUpstream: ...


class ToolServe(Protocol):
    """flightdeck_core.sdk_bridge.serve: runs an MCP SDK server over a byte transport
    until the transport closes."""

    def __call__(self, sdk_server: object, transport: Transport) -> Coroutine[object, object, None]: ...


class ClientTransportFactory(Protocol):
    """flightdeck_core.sdk_bridge.ClientTransport: what the MCP SDK Client accepts."""

    def __call__(self, transport: Transport) -> object: ...


class ProxyLoop(Protocol):
    async def run(self) -> None:
        """Pump messages until the client transport closes."""
        ...


class ProxySessionFactory(Protocol):
    """flightdeck_core.ProxySession: reads frames from the agent's side of a transport,
    exchanges each through ``exchanger`` and writes the responses back. Positional, as
    the runner calls it, so the adapter's own parameter names do not matter."""

    def __call__(
        self, client_transport: Transport, exchanger: Exchanger, context_for: ContextFactory, /
    ) -> ProxyLoop: ...


class TrajectorySessionLike(Protocol):
    """flightdeck.session.TrajectorySession: owns step order and contexts for one trial.
    Also what the gateway routes a token to (flightdeck.gateway.ports.GatewaySession)."""

    @property
    def coordinator(self) -> TrajectoryCoordinator: ...

    async def exchange(self, channel: Channel, era: Era, request: Frame) -> Frame | None: ...


class TrajectorySessionFactory(Protocol):
    def __call__(
        self,
        run_id: str,
        task_id: str,
        trial_index: int,
        coordinator: TrajectoryCoordinator,
        exchangers: Mapping[Channel, Exchanger],
    ) -> TrajectorySessionLike: ...


class CoordinatorFactory(Protocol):
    """flightdeck.session.LocalCoordinator."""

    def __call__(self, clock: Clock) -> TrajectoryCoordinator: ...


class FaultStageLike(Interceptor, Protocol):
    """flightdeck.faults.FaultStage: the faults slot, told about requests replay served."""

    def observe_served(self, served: ServedExchange) -> None: ...

    def reached_dependency(self, faults: Sequence[InjectedFault]) -> bool: ...


class FaultStageFactory(Protocol):
    """flightdeck.faults.FaultStage for one channel."""

    def __call__(
        self, schedule: FaultSchedule, clock: Clock, channel: Channel, eligible: frozenset[str]
    ) -> FaultStageLike: ...


class LoadedPlanLike(Protocol):
    """flightdeck.faults.LoadedPlan."""

    @property
    def plan(self) -> FaultPlan: ...

    @property
    def plan_hash(self) -> str: ...


class PlanSource(Protocol):
    """Fault plans by id (faultplans/<id>.toml, through flightdeck.faults.load_plan)."""

    def load(self, plan_id: str) -> LoadedPlanLike: ...


class GatewayRegistry(Protocol):
    """Routes ``/t/<token>/v1/...`` on the gateway app to a trial's session."""

    def register(self, token: str, session: TrajectorySessionLike, incidents: TrialIncidents) -> None:
        """``incidents`` receives the infrastructure failures the gateway reports for the trial."""
        ...

    def unregister(self, token: str) -> None: ...


class ProviderUpstreamFactory(Protocol):
    """flightdeck.providers.ProviderUpstream: a Provider as the model pipeline's upstream."""

    def __call__(self, provider: Provider) -> Upstream: ...


class TrialCoordinates(Protocol):
    """What a provider may key its randomness on (the simulated model's draws)."""

    @property
    def subject(self) -> str: ...

    @property
    def task(self) -> str: ...

    @property
    def seed(self) -> int: ...

    @property
    def trial(self) -> int: ...


class ProviderSource(Protocol):
    """Providers per trial. Hosted providers are shared; the simulated provider keys its
    draws on the plan hash and the trial's coordinates."""

    def for_trial(self, coordinates: TrialCoordinates, plan_hash: str) -> Provider: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class HarnessParts:
    """Every adapter a trial is assembled from. Built once, in cli/compose.py."""

    pipeline: PipelineFactory
    memory_pair: TransportPairFactory
    transport_upstream: TransportUpstreamFactory
    serve_tool: ToolServe
    client_transport: ClientTransportFactory
    proxy: ProxySessionFactory
    coordinator: CoordinatorFactory
    session: TrajectorySessionFactory
    noop_policy: Interceptor
    """Stateless, so one instance serves every trial."""
    cassette_stage: CassetteStageFactory
    replay_upstream: Callable[[], Upstream]
    """flightdeck.cassette.ReplayUpstream: absorbs notifications, refuses requests."""
    fault_stage: FaultStageFactory
    schedule: FaultScheduleFactory
    tool_renderer: RendererFactory
    model_renderer: RendererFactory
    redactor: Redactor
    provider_upstream: ProviderUpstreamFactory
    gateway_app: ASGIApp
    gateway_registry: GatewayRegistry
    plans: PlanSource
    providers: ProviderSource


class StatePaths(Protocol):
    """Per-worker state files and long-lived tool servers."""

    def state_path(self, subject: str) -> Path: ...

    def server(self, subject: str) -> object: ...


__all__ = [
    "ClientTransportFactory",
    "CoordinatorFactory",
    "FaultStageFactory",
    "FaultStageLike",
    "GatewayRegistry",
    "HarnessParts",
    "LoadedPlanLike",
    "PipelineFactory",
    "PlanSource",
    "ProviderSource",
    "ProviderUpstreamFactory",
    "ProxyLoop",
    "ProxySessionFactory",
    "PumpedUpstream",
    "RendererFactory",
    "StatePaths",
    "ToolServe",
    "TrajectorySessionFactory",
    "TrajectorySessionLike",
    "TransportPairFactory",
    "TransportUpstreamFactory",
    "TrialCoordinates",
]
