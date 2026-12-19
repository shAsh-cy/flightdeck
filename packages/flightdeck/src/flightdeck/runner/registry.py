"""The gateway's session registry for in-process trials (flightdeck.gateway.ports).

Each running trial registers its session under its route token. The gateway reports
infrastructure failures it sees (a provider that broke) back through the registry,
so the trial ends ``errored`` whatever the agent made of the HTTP error (I5).
"""

from __future__ import annotations

from dataclasses import dataclass

from flightdeck.contracts.errors import ConfigError, InfrastructureError
from flightdeck.gateway.ports import HubInfo
from flightdeck.runner.observe import TrialIncidents
from flightdeck.runner.ports import TrajectorySessionLike


@dataclass(frozen=True, slots=True)
class _Entry:
    session: TrajectorySessionLike
    incidents: TrialIncidents


class TrialRegistry:
    """Token to session for the trials running in this process."""

    __slots__ = ("_entries",)

    def __init__(self) -> None:
        self._entries: dict[str, _Entry] = {}

    def register(self, token: str, session: TrajectorySessionLike, incidents: TrialIncidents) -> None:
        if token in self._entries:
            raise ConfigError(f"route token {token} is already in use")
        self._entries[token] = _Entry(session, incidents)

    def unregister(self, token: str) -> None:
        self._entries.pop(token, None)

    def get(self, token: str) -> TrajectorySessionLike | None:
        entry = self._entries.get(token)
        return None if entry is None else entry.session

    def info(self, token: str) -> HubInfo | None:  # noqa: ARG002 - SessionRegistry protocol
        """In-process trials have no stdio proxy to join them, so there is no hub."""
        return None

    def report_infrastructure_error(self, token: str, error: InfrastructureError) -> None:
        entry = self._entries.get(token)
        if entry is not None:
            entry.incidents.note(error)

    def __len__(self) -> int:
        return len(self._entries)


__all__ = ["TrialRegistry"]
