"""What the gateway needs from the trial session and the registry that owns sessions.

These are local Protocols so the gateway does not depend on the session module
being finished: the trajectory session (flightdeck.session) and the runner's
registry satisfy them structurally.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

import msgspec

from flightdeck.contracts.errors import InfrastructureError
from flightdeck.contracts.ports import BeginRequest, HubInfo, TrajectoryCoordinator
from flightdeck_core.types import Channel, Era, Frame

__all__ = [
    "BeginRequest",
    "FinalStatusBody",
    "GatewaySession",
    "HubInfo",
    "IncidentRequest",
    "SessionRegistry",
    "TrajectoryFinisher",
]


class FinalStatusBody(msgspec.Struct, frozen=True, kw_only=True):
    """Body of ``POST /hub/{token}/finish``: the final status the agent declared, as
    the agent printed it. Fields the gateway does not need are ignored."""

    status: str
    summary: str = ""


class IncidentRequest(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Body of ``POST /hub/{token}/incident``: an infrastructure failure the stdio proxy
    saw (a tool server that exited mid-call), so the trial ends ``errored`` (I5)."""

    message: str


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


@runtime_checkable
class TrajectoryFinisher(Protocol):
    """A registry that hosts process-mode trajectories and can conclude one.

    ``final`` is None when the agent declared no final status. Returns the JSON
    document describing the trial's result, or None for an unknown token.
    """

    async def finish(self, token: str, final: FinalStatusBody | None) -> bytes | None: ...
