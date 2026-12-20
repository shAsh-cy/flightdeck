"""Model-channel operators (OpenAI-compatible Chat Completions over HTTP).

Error bodies follow the OpenAI shape {"error": {"message", "type", "code"}} so a client
library parses them as it would a real provider's.

A streamed response (an event stream of chat.completion.chunk events) is edited in its
chunks so that the completion it assembles to has the same fault as a non-streamed
one; the events stay well formed and the stream still ends with ``data: [DONE]``
(docs/FAULTS.md section 5.1).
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
from flightdeck_core.chatstream import (
    StreamEvent,
    choices_of,
    encode_stream,
    is_event_stream,
    keep_window,
    parse_stream,
    text_runs,
)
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


def _stream_of(exchange: Exchange) -> list[StreamEvent] | None:
    """The response's events when it is a successful event stream, else None."""
    response = exchange.response
    if response.status not in (None, 200) or not is_event_stream(response.headers):
        return None
    return parse_stream(response.body)


def _edited(exchange: Exchange, events: list[StreamEvent]) -> Frame:
    return msgspec.structs.replace(exchange.response, body=encode_stream(events))


def _cut_stream(events: list[StreamEvent], keep: float) -> bool:
    """length_cutoff on a stream: choice 0's content cut, its tool-call deltas dropped,
    its finish_reason ``length``. False when no chunk has a choice 0."""
    first = [(event, choice) for event, index, choice in choices_of(events) if index == 0]
    if not first:
        return False
    content = text_runs(events).get((0, "content"), [])
    keep_window(content, 0, int(sum(len(fragment.text) for fragment in content) * keep))
    for event, choice in first:
        delta = choice.get("delta")
        if isinstance(delta, dict) and delta.pop("tool_calls", None) is not None:
            event.edited = True
    finishing = [(event, choice) for event, choice in first if choice.get("finish_reason") is not None]
    for event, choice in finishing or first[-1:]:
        choice["finish_reason"] = "length"
        event.edited = True
    return True


class LengthCutoff:
    """The model stopped at its token limit: content cut short, tool calls lost."""

    def apply(self, exchange: Exchange, fault: InjectedFault) -> Frame | None:
        keep = float_param(fault, "keep_fraction")
        events = _stream_of(exchange)
        if events is not None:
            return _edited(exchange, events) if _cut_stream(events, keep) else None

        def edit(choice: dict[str, object], message: dict[str, object]) -> bool:
            content = message.get("content")
            text = content if isinstance(content, str) else ""
            message["content"] = text[: int(len(text) * keep)]
            message.pop("tool_calls", None)
            choice["finish_reason"] = "length"
            return True

        return _edit_first_choice(exchange, edit)


def _half(arguments: str) -> tuple[int, int] | None:
    """The span of ``arguments`` malformed_tool_call keeps: the first half of the stripped
    text. None when that span is all of it or still parses as JSON."""
    text = arguments.strip()
    cut = text[: len(text) // 2]
    if cut == arguments or is_json(cut):
        return None
    start = len(arguments) - len(arguments.lstrip())
    return start, start + len(cut)


def _cut_stream_arguments(events: list[StreamEvent]) -> bool:
    runs = text_runs(events)
    calls = sorted(
        (key[2], fragments)
        for key, fragments in runs.items()
        if key[0] == 0 and key[1] == "tool_calls" and key[3] == "arguments" and isinstance(key[2], int)
    )
    if not calls:
        return False
    fragments = calls[0][1]
    span = _half("".join(fragment.text for fragment in fragments))
    if span is None:
        return False
    keep_window(fragments, *span)
    return True


def _cut_arguments(choice: dict[str, object], message: dict[str, object]) -> bool:
    del choice
    calls = message.get("tool_calls")
    first = calls[0] if isinstance(calls, list) and calls else None
    function = first.get("function") if isinstance(first, dict) else None
    arguments = function.get("arguments") if isinstance(function, dict) else None
    if not isinstance(function, dict) or not isinstance(arguments, str):
        return False
    span = _half(arguments)
    if span is None:
        return False
    function["arguments"] = arguments[span[0] : span[1]]
    return True


class MalformedToolCall:
    """The first tool call's arguments are cut to text that is not valid JSON."""

    def apply(self, exchange: Exchange, fault: InjectedFault) -> Frame | None:
        del fault
        events = _stream_of(exchange)
        if events is not None:
            return _edited(exchange, events) if _cut_stream_arguments(events) else None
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
