"""The trajectory session: builds each exchange's Context and runs the channel pipelines."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from flightdeck.cassette.keys import key_of
from flightdeck.contracts.ports import TrajectoryCoordinator
from flightdeck.session.errors import SessionWiringError
from flightdeck_core.types import Channel, Context, ContextFactory, Era, Exchanger, Frame

__all__ = ["TrajectorySession"]


class TrajectorySession:
    """One trial's trajectory across both channels.

    The pipeline (an Exchanger) redacts the request and then asks the session
    for its Context; the session keys the redacted request (normalise plus
    key_for, or "" for unknown frames) and takes a step ticket from the
    coordinator. Labels are left at the default empty map.
    """

    __slots__ = ("_coordinator", "_exchangers", "_run_id", "_task_id", "_trial_index")

    def __init__(
        self,
        run_id: str,
        task_id: str,
        trial_index: int,
        coordinator: TrajectoryCoordinator,
        exchangers: Mapping[Channel, Exchanger],
    ) -> None:
        self._run_id = run_id
        self._task_id = task_id
        self._trial_index = trial_index
        self._coordinator = coordinator
        self._exchangers = MappingProxyType(dict(exchangers))

    @property
    def coordinator(self) -> TrajectoryCoordinator:
        """The step order of this trajectory. In process mode the gateway's hub hands
        its tickets to the stdio proxy, so both channels share one order."""
        return self._coordinator

    async def exchange(self, channel: Channel, era: Era, request: Frame) -> Frame | None:
        """Run ``request`` through the channel's pipeline; the redacted response, or
        None for notifications."""
        exchanger = self._exchangers.get(channel)
        if exchanger is None:
            raise SessionWiringError(f"no pipeline for the {channel.value} channel")
        if request.channel is not channel:
            raise SessionWiringError(
                f"a {request.channel.value} frame was sent on the {channel.value} channel"
            )
        return await exchanger.exchange(request, self.context_factory(channel, era))

    def context_factory(self, channel: Channel, era: Era) -> ContextFactory:
        """The ContextFactory for one exchange on ``channel`` in ``era``."""

        async def context_for(redacted: Frame) -> Context:
            key = key_of(channel, redacted)
            ticket = await self._coordinator.begin(channel, key)
            return Context(
                channel=channel,
                era=era,
                run_id=self._run_id,
                task_id=self._task_id,
                trial_index=self._trial_index,
                step_index=ticket.step,
                virtual_time_ms=ticket.vt_ms,
                request_key=key,
                occurrence=ticket.occurrence,
            )

        return context_for
