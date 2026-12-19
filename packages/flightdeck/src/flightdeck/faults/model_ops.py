"""Model-channel operators (OpenAI-compatible Chat Completions over HTTP).

Error bodies follow the OpenAI shape {"error": {"message", "type", "code"}} so a client
library parses them as it would a real provider's.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from types import MappingProxyType

import msgspec

from flightdeck.contracts.faultplan import ModelOperator
from flightdeck.contracts.ports import Clock
from flightdeck.faults.bodies import decode_object, encode, http_error_frame, is_json
from flightdeck.faults.operators import Exchange, FailOperator, OperatorTable, ResponseOperator
from flightdeck.faults.params import float_param, int_param
from flightdeck.faults.timing import elapsed_ms
from flightdeck_core.types import Frame, InjectedFault

__all__ = ["model_operators"]

_STATUS_TEXT = MappingProxyType({500: "internal server error", 503: "service unavailable"})


class Timeout:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    def render(self, request: Frame, fault: InjectedFault) -> Frame:
        del request
        self._clock.advance(elapsed_ms(fault))
        return http_error_frame(
            504, {"message": "upstream request timed out", "type": "timeout", "code": "timeout"}
        )


class RateLimit:
    def render(self, request: Frame, fault: InjectedFault) -> Frame:
        del request
        # Retry-After carries whole seconds; rounding up never lets a client that obeys
        # it retry inside the window.
        seconds = math.ceil(float_param(fault, "retry_after_s"))
        error = {"message": "rate limited", "type": "rate_limit_error", "code": "rate_limit_exceeded"}
        return http_error_frame(429, error, (("retry-after", str(seconds)),))


class ServerError:
    def render(self, request: Frame, fault: InjectedFault) -> Frame:
        del request
        status = int_param(fault, "status")
        error = {"message": _STATUS_TEXT[status], "type": "server_error", "code": "server_error"}
        return http_error_frame(status, error)


type MessageEdit = Callable[[dict[str, object], dict[str, object]], bool]
"""Edits (choice, message) in place; returns False if the operator does not apply."""


def _edit_first_choice(exchange: Exchange, edit: MessageEdit) -> Frame | None:
    response = exchange.response
    body = decode_object(response.body) if response.status in (None, 200) else None
    choices = None if body is None else body.get("choices")
    if body is None or not isinstance(choices, list) or not choices:
        return None
    choice = choices[0]
    message = choice.get("message") if isinstance(choice, dict) else None
    if not isinstance(choice, dict) or not isinstance(message, dict) or not edit(choice, message):
        return None
    return msgspec.structs.replace(response, body=encode(body))


class LengthCutoff:
    """The model stopped at its token limit: content cut short, tool calls lost."""

    def apply(self, exchange: Exchange, fault: InjectedFault) -> Frame | None:
        keep = float_param(fault, "keep_fraction")

        def edit(choice: dict[str, object], message: dict[str, object]) -> bool:
            content = message.get("content")
            text = content if isinstance(content, str) else ""
            message["content"] = text[: int(len(text) * keep)]
            message.pop("tool_calls", None)
            choice["finish_reason"] = "length"
            return True

        return _edit_first_choice(exchange, edit)


def _cut_arguments(choice: dict[str, object], message: dict[str, object]) -> bool:
    del choice
    calls = message.get("tool_calls")
    first = calls[0] if isinstance(calls, list) and calls else None
    function = first.get("function") if isinstance(first, dict) else None
    arguments = function.get("arguments") if isinstance(function, dict) else None
    if not isinstance(function, dict) or not isinstance(arguments, str):
        return False
    text = arguments.strip()
    cut = text[: len(text) // 2]
    if cut == arguments or is_json(cut):
        return False
    function["arguments"] = cut
    return True


class MalformedToolCall:
    """The first tool call's arguments are cut to text that is not valid JSON."""

    def apply(self, exchange: Exchange, fault: InjectedFault) -> Frame | None:
        del fault
        return _edit_first_choice(exchange, _cut_arguments)


def model_operators(clock: Clock) -> OperatorTable:
    """Every model-channel operator, wired to the trial's clock."""
    fail: dict[str, FailOperator] = {
        ModelOperator.TIMEOUT: Timeout(clock),
        ModelOperator.RATE_LIMIT: RateLimit(),
        ModelOperator.SERVER_ERROR: ServerError(),
    }
    respond: dict[str, ResponseOperator] = {
        ModelOperator.LENGTH_CUTOFF: LengthCutoff(),
        ModelOperator.MALFORMED_TOOL_CALL: MalformedToolCall(),
    }
    return OperatorTable(fail=MappingProxyType(fail), respond=MappingProxyType(respond))
