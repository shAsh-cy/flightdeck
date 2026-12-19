"""Tool-channel operators (MCP over JSON-RPC). Renderings follow docs/SUBJECTS.md section 3."""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

import msgspec

from flightdeck.canonical.seeds import uniform
from flightdeck.contracts.faultplan import ToolOperator
from flightdeck.contracts.ports import Clock
from flightdeck.faults.bodies import (
    StructuredEdit,
    cut,
    decode_object,
    edit_structured,
    encode,
    has_result,
    tool_error_frame,
)
from flightdeck.faults.operators import Exchange, FailOperator, OperatorTable, ResponseOperator
from flightdeck.faults.params import float_param, int_param, mapping_param, str_param
from flightdeck_core.jsonrpc import JsonRpcError, error_response, request_id, with_id
from flightdeck_core.types import Frame, InjectedFault

__all__ = ["RATE_LIMIT_CODE", "SERVER_ERROR_CODE", "TIMEOUT_CODE", "tool_operators"]

TIMEOUT_CODE: Final = -32001
RATE_LIMIT_CODE: Final = -32029
SERVER_ERROR_CODE: Final = -32603


def _timeout_frame(clock: Clock, request: Frame, fault: InjectedFault) -> Frame:
    # The agent waited for the whole timeout before giving up, whichever side of the
    # commit the fault sits on.
    clock.advance(int_param(fault, "timeout_ms"))
    return tool_error_frame(request, TIMEOUT_CODE, "request timed out", {"kind": "timeout"})


class TimeoutBeforeCommit:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    def render(self, request: Frame, fault: InjectedFault) -> Frame:
        return _timeout_frame(self._clock, request, fault)


class RateLimit:
    def render(self, request: Frame, fault: InjectedFault) -> Frame:
        data = {"kind": "rate_limit", "retry_after_s": float_param(fault, "retry_after_s")}
        return tool_error_frame(request, RATE_LIMIT_CODE, "rate limited", data)


class ServerError:
    def render(self, request: Frame, fault: InjectedFault) -> Frame:
        del fault
        return tool_error_frame(request, SERVER_ERROR_CODE, "internal error")


class TimeoutAfterCommit:
    """The tool ran (its side effect happened) but the agent sees a timeout."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    def apply(self, exchange: Exchange, fault: InjectedFault) -> Frame | None:
        error = _timeout_frame(self._clock, exchange.request, fault)
        return msgspec.structs.replace(exchange.response, body=error.body)


def _with_body(exchange: Exchange, body: bytes | None) -> Frame | None:
    return None if body is None else msgspec.structs.replace(exchange.response, body=body)


PARSE_ERROR: Final[int] = -32700


def _unparseable(exchange: Exchange, received: bytes | None) -> Frame | None:
    """Deliver a cut body the way a client's transport reports a response it cannot parse.

    A raw cut line has no readable id, so an MCP client can never match it to its request
    and waits forever (the SDK drops unparseable lines). Real clients surface that as a
    per-request parse error once the request times out; here the error is immediate and
    carries the cut text, so the agent sees the corrupted bytes and the harness stays
    finite (docs/ADR/0013-unparseable-tool-responses.md).
    """
    if received is None:
        return None
    data = {"kind": "malformed", "received": received.decode("utf-8", errors="replace")}
    body = error_response(exchange.request.body, PARSE_ERROR, "response is not valid JSON", data)
    return _with_body(exchange, body)


class Malformed:
    def apply(self, exchange: Exchange, fault: InjectedFault) -> Frame | None:
        body = exchange.response.body
        if str_param(fault, "mode") == "wrong_types":
            return _with_body(exchange, edit_structured(body, lambda content: encode(content).decode()))
        return _unparseable(exchange, cut(body, 0.5) if has_result(body) else None)


def _first_half_of_items(content: dict[str, object]) -> object | None:
    items = content.get("items")
    if not isinstance(items, list) or not items:
        return None
    content["items"] = items[: len(items) // 2]
    return content


class Truncate:
    def apply(self, exchange: Exchange, fault: InjectedFault) -> Frame | None:
        body = exchange.response.body
        if str_param(fault, "mode") == "items":
            return _with_body(exchange, edit_structured(body, _first_half_of_items))
        keep = float_param(fault, "keep_fraction")
        return _unparseable(exchange, cut(body, keep) if has_result(body) else None)


def _request_cursor(request: Frame) -> str | None:
    message = decode_object(request.body)
    params = None if message is None else message.get("params")
    arguments = params.get("arguments") if isinstance(params, dict) else None
    cursor = arguments.get("cursor") if isinstance(arguments, dict) else None
    return cursor if isinstance(cursor, str) else None


class DropCursor:
    """remove: the listing looks finished early. repeat: the listing points back at the
    page just served, so a client that follows cursors blindly loops."""

    def apply(self, exchange: Exchange, fault: InjectedFault) -> Frame | None:
        if str_param(fault, "mode") == "remove":
            return _with_body(exchange, edit_structured(exchange.response.body, _remove_cursor))
        cursor = _request_cursor(exchange.request)
        if cursor is None:
            # A first page has no cursor of its own to repeat.
            return None
        return _with_body(exchange, edit_structured(exchange.response.body, _set_cursor(cursor)))


def _remove_cursor(content: dict[str, object]) -> object | None:
    if not isinstance(content.get("next_cursor"), str):
        return None
    content["next_cursor"] = None
    return content


def _set_cursor(cursor: str) -> StructuredEdit:
    def edit(content: dict[str, object]) -> object | None:
        if "items" not in content or content.get("next_cursor") == cursor:
            return None
        content["next_cursor"] = cursor
        return content

    return edit


def _retyped(value: object, target: str) -> object:
    if target == "null":
        return None
    return value if isinstance(value, str) else encode(value).decode()


class _Drift:
    """One pass of renames and type changes over a JSON value, remembering whether
    anything changed (an operator that changes nothing does not fire)."""

    def __init__(self, renames: dict[str, str], retype: dict[str, str]) -> None:
        self._renames = renames
        self._retype = retype
        self.changed = False

    def walk(self, value: object) -> object:
        if isinstance(value, list):
            return [self.walk(item) for item in value]
        if not isinstance(value, dict):
            return value
        out: dict[str, object] = {}
        for key, item in value.items():
            new_item = self.walk(item)
            if key in self._retype:
                new_item = _retyped(new_item, self._retype[key])
            new_key = self._renames.get(str(key), str(key))
            self.changed = self.changed or new_key != key or new_item != item
            out[new_key] = new_item
        return out


class SchemaDrift:
    def apply(self, exchange: Exchange, fault: InjectedFault) -> Frame | None:
        drift = _Drift(mapping_param(fault, "renames"), mapping_param(fault, "retype"))

        def edit(content: dict[str, object]) -> object | None:
            drifted = drift.walk(content)
            return drifted if drift.changed else None

        return _with_body(exchange, edit_structured(exchange.response.body, edit))


class StaleRead:
    """Serves the response the same request got ``n`` occurrences earlier, as a lagging
    replica would. The JSON-RPC id is rewritten to the current request's."""

    def apply(self, exchange: Exchange, fault: InjectedFault) -> Frame | None:
        earlier = exchange.earlier.get(exchange.occurrence - int_param(fault, "n"))
        if earlier is None:
            return None
        try:
            body = with_id(earlier.body, request_id(exchange.request.body))
        except JsonRpcError:
            return None
        return _with_body(exchange, body)


class Latency:
    """Advances virtual time; the bytes are unchanged."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    def apply(self, exchange: Exchange, fault: InjectedFault) -> Frame | None:
        low, high = int_param(fault, "min_ms"), int_param(fault, "max_ms")
        # fault.draw is itself a function of the full coordinates, so it stands in for
        # plan hash, seed, subject, task and trial here.
        u = uniform(fault.draw, fault.channel.value, fault.target, fault.ordinal, fault.attempt, "latency")
        self._clock.advance(low + min(int(u * (high - low + 1)), high - low))
        return exchange.response


def tool_operators(clock: Clock) -> OperatorTable:
    """Every tool-channel operator, wired to the trial's clock."""
    fail: dict[str, FailOperator] = {
        ToolOperator.TIMEOUT_BEFORE_COMMIT: TimeoutBeforeCommit(clock),
        ToolOperator.RATE_LIMIT: RateLimit(),
        ToolOperator.SERVER_ERROR: ServerError(),
    }
    respond: dict[str, ResponseOperator] = {
        ToolOperator.TIMEOUT_AFTER_COMMIT: TimeoutAfterCommit(clock),
        ToolOperator.MALFORMED: Malformed(),
        ToolOperator.TRUNCATE: Truncate(),
        ToolOperator.DROP_CURSOR: DropCursor(),
        ToolOperator.SCHEMA_DRIFT: SchemaDrift(),
        ToolOperator.STALE_READ: StaleRead(),
        ToolOperator.LATENCY: Latency(clock),
    }
    return OperatorTable(fail=MappingProxyType(fail), respond=MappingProxyType(respond))
