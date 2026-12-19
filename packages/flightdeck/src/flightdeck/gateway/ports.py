"""What the gateway needs from the trial session and the registry that owns sessions.

These are local Protocols so the gateway does not depend on the session module
being finished: the trajectory session (flightdeck.session) and the runner's
registry satisfy them structurally.
"""

from __future__ import annotations

from typing import Protocol

from flightdeck.contracts.errors import InfrastructureError
from flightdeck.contracts.ports import BeginRequest, HubInfo, TrajectoryCoordinator
from flightdeck_core.types import Channel, Era, Frame

__all__ = ["BeginRequest", "GatewaySession", "HubInfo", "SessionRegistry"]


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
