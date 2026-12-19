"""One model turn's tool calls: run them, answer each with a tool message, and
recognise ``final_status``, the only way a task ends as reported (H2)."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from flightdeck_subjects.agents.loop.adapter import ToolAdapter
from flightdeck_subjects.agents.loop.concurrency import OrderLocks, PlannedCall, run_concurrently
from flightdeck_subjects.agents.loop.envelope import error_envelope
from flightdeck_subjects.agents.loop.model import ToolCallRequest
from flightdeck_subjects.agents.loop.outcomes import Failure, JsonObject
from flightdeck_subjects.contracts import FINAL_STATUS_TOOL, FinalStatus, ToolEnvelope

REPORTED_STATUSES: Final[Mapping[str, Literal["done", "failed", "unconfirmed"]]] = {
    "done": "done",
    "failed": "failed",
    "unconfirmed": "unconfirmed",
}


@dataclass(frozen=True, slots=True)
class TurnResult:
    messages: list[JsonObject]
    final: FinalStatus | None


def plan(request: ToolCallRequest) -> PlannedCall:
    try:
        parsed = json.loads(request.arguments or "{}")
    except ValueError:
        parsed = None
    arguments = {str(k): v for k, v in parsed.items()} if isinstance(parsed, dict) else None
    return PlannedCall(request.id, request.name, arguments)


def parse_final(call: PlannedCall) -> FinalStatus | Failure:
    arguments = call.arguments or {}
    status = REPORTED_STATUSES.get(str(arguments.get("status")))
    if status is None:
        return Failure("malformed", "status must be done, failed or unconfirmed")
    return FinalStatus(status=status, summary=str(arguments.get("summary", "")))


def tool_message(call: PlannedCall, envelope: ToolEnvelope) -> JsonObject:
    return {"role": "tool", "tool_call_id": call.call_id, "content": envelope.to_json()}


class TurnRunner:
    def __init__(self, adapter: ToolAdapter) -> None:
        self._adapter = adapter
        self._locks = OrderLocks()

    async def run(self, requests: Sequence[ToolCallRequest]) -> TurnResult:
        calls = [plan(request) for request in requests]
        tool_calls = [call for call in calls if call.name != FINAL_STATUS_TOOL]
        envelopes = dict(
            zip(
                (call.call_id for call in tool_calls),
                await run_concurrently(tool_calls, self._adapter.call, self._locks),
                strict=True,
            )
        )
        final: FinalStatus | None = None
        messages: list[JsonObject] = []
        for call in calls:
            if call.name != FINAL_STATUS_TOOL:
                messages.append(tool_message(call, envelopes[call.call_id]))
                continue
            reported = parse_final(call)
            if isinstance(reported, Failure):
                messages.append(tool_message(call, error_envelope(reported)))
            elif final is None:
                final = reported
        return TurnResult(messages, final)
