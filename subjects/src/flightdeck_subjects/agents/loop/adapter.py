"""The tool adapter: one model-facing call in, one ToolEnvelope out."""

from __future__ import annotations

from flightdeck_subjects.agents.loop.channel import ToolChannel
from flightdeck_subjects.agents.loop.concurrency import PlannedCall
from flightdeck_subjects.agents.loop.consistency import ReadYourWrites
from flightdeck_subjects.agents.loop.convert import ResultView, server_arguments
from flightdeck_subjects.agents.loop.envelope import envelope_for, error_envelope
from flightdeck_subjects.agents.loop.idempotency import with_idempotency_key
from flightdeck_subjects.agents.loop.outcomes import CallOutcome, Failure, JsonObject, Success
from flightdeck_subjects.agents.loop.pagination import list_all
from flightdeck_subjects.agents.loop.tools import LIST_TOOLS, WRITE_TOOLS
from flightdeck_subjects.agents.loop.units import ArgumentError
from flightdeck_subjects.contracts import ToolEnvelope


def with_cursor(arguments: JsonObject, cursor: str | None) -> JsonObject:
    # The first page carries no cursor at all, so its request matches a plain call.
    return arguments if cursor is None else {**arguments, "cursor": cursor}


class ToolAdapter:
    def __init__(self, channel: ToolChannel, tool_names: frozenset[str], zone: str) -> None:
        self._channel = channel
        self._tool_names = tool_names
        self._zone = zone
        self._view = ResultView(zone)
        self._reads = ReadYourWrites()

    async def call(self, call: PlannedCall) -> ToolEnvelope:
        if call.arguments is None:
            return error_envelope(Failure("malformed", "tool call arguments are not a JSON object"))
        if call.name not in self._tool_names:
            return error_envelope(Failure("malformed", f"unknown tool: {call.name}"))
        try:
            arguments = with_idempotency_key(call.name, server_arguments(call.arguments, self._zone))
        except ArgumentError as error:
            return error_envelope(Failure("malformed", str(error)))
        return envelope_for(await self._dispatch(call.name, arguments), self._view)

    async def _dispatch(self, name: str, arguments: JsonObject) -> CallOutcome:
        if name in LIST_TOOLS:
            return await list_all(lambda cursor: self._channel.call(name, with_cursor(arguments, cursor)))
        if name in WRITE_TOOLS:
            outcome = await self._channel.call(name, arguments)
            if isinstance(outcome, Success):
                self._reads.remember(outcome.result)
            return outcome
        return await self._reads.read(arguments, lambda: self._channel.call(name, arguments))
