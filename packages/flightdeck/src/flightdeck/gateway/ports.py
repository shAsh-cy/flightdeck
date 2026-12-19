"""What the gateway needs from the trial session and the registry that owns sessions.

These are local Protocols so the gateway does not depend on the session module
being finished: the trajectory session (flightdeck.session) and the runner's
registry satisfy them structurally.
"""

from __future__ import annotations

from typing import Protocol

import msgspec

from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.errors import InfrastructureError
from flightdeck.contracts.ports import TrajectoryCoordinator
from flightdeck_core.types import Channel, Era, Frame

__all__ = ["BeginRequest", "GatewaySession", "HubInfo", "SessionRegistry"]


class HubInfo(msgspec.Struct, frozen=True, kw_only=True):
    """Everything the stdio proxy needs to join a trajectory in process mode.

    Served as JSON by ``GET /hub/{token}/info``; the proxy decodes the same
    shape (flightdeck.proxy.hub.HubInfo).
    """

    run_id: str
    mode: Mode
    cassette_dir: str
    """The cassette directory the proxy replays from (replay modes)."""
    spool_path: str
    """Where the proxy appends its tool-channel StepDrafts; the gateway's writer merges it."""
    fault_plan_path: str | None
    plan_hash: str
    seed: int
    subject: str
    task: str
    trial: int
    eligible: tuple[str, ...]
    """Tool names the fault plan may target in this task."""
    model: str
    """Model id listed by ``GET /t/{token}/v1/models``."""


class BeginRequest(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Body of ``POST /hub/{token}/begin``."""

    channel: Channel
    key: str


class GatewaySession(Protocol):
    """One trajectory as the gateway sees it (the TrajectorySession)."""

    @property
    def coordinator(self) -> TrajectoryCoordinator: ...

    async def exchange(self, channel: Channel, era: Era, request: Frame) -> Frame | None:
        """Run ``request`` through the channel's pipeline. Raises InfrastructureError
        for failures Flightdeck did not inject."""
        ...


class SessionRegistry(Protocol):
    """Maps per-trajectory tokens to sessions. Owned by the runner or the gateway command."""

    def get(self, token: str) -> GatewaySession | None: ...

    def info(self, token: str) -> HubInfo | None: ...

    def report_infrastructure_error(self, token: str, error: InfrastructureError) -> None:
        """Tell the owner of the trial that it must end as ``errored`` (I5)."""
        ...
