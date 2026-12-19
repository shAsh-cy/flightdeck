"""Post-commit operators on both channels, and when they do not apply."""

from __future__ import annotations

import json
from collections.abc import Mapping

import pytest

from flightdeck.canonical.clock import VirtualClock
from flightdeck.faults.bodies import cut, edit_structured
from flightdeck.faults.model_ops import model_operators
from flightdeck.faults.operators import Exchange
from flightdeck.faults.tool_ops import tool_operators
from flightdeck_core.types import Channel, Direction, Frame, FrameKind, InjectedFault


def call(name: str = "search_products", arguments: Mapping[str, object] | None = None, rid: int = 7) -> Frame:
    body = {
        "jsonrpc": "2.0",
        "id": rid,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments or {}},
    }
    return Frame(
        channel=Channel.TOOL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.REQUEST,
        body=json.dumps(body).encode(),
        method="tools/call",
    )


def result(structured: object, rid: int = 7, mirror: bool = True) -> Frame:
    content = [{"type": "text", "text": json.dumps(structured)}] if mirror else []
    body = {
        "jsonrpc": "2.0",
        "id": rid,
        "result": {"content": content, "structuredContent": structured, "isError": False},
    }
    return Frame(
        channel=Channel.TOOL,
        direction=Direction.TO_CLIENT,
        kind=FrameKind.RESPONSE,
        body=json.dumps(body).encode(),
    )


def listing(items: int = 4, cursor: str | None = "c2") -> dict[str, object]:
    return {
        "items": [{"product_id": f"P{i}", "price_minor": 100 * i, "start": "x"} for i in range(items)],
        "total_count": 10,
        "next_cursor": cursor,
    }


def tool_fault(operator: str, **params: object) -> InjectedFault:
    return InjectedFault(operator=operator, channel=Channel.TOOL, target="search_products", params=params)


def apply_tool(
    operator: str, exchange: Exchange, clock: VirtualClock | None = None, **params: object
) -> Frame | None:
    table = tool_operators(clock or VirtualClock())
    return table.respond[operator].apply(exchange, tool_fault(operator, **params))


def structured_of(frame: Frame) -> object:
    return json.loads(frame.body)["result"]["structuredContent"]


def text_of(frame: Frame) -> object:
    return json.loads(json.loads(frame.body)["result"]["content"][0]["text"])


def test_timeout_after_commit_replaces_response_and_advances_time() -> None:
    clock = VirtualClock()
    out = apply_tool("timeout_after_commit", Exchange(call(), result(listing())), clock, timeout_ms=1234)
    assert out is not None
    assert json.loads(out.body) == {
        "jsonrpc": "2.0",
        "id": 7,
        "error": {"code": -32001, "message": "request timed out", "data": {"kind": "timeout"}},
    }
    assert clock.now_ms() == 1234


def test_malformed_invalid_json_cuts_mid_object() -> None:
    response = result(listing())
    out = apply_tool("malformed", Exchange(call(), response), mode="invalid_json")
    assert out is not None
    received = parse_error_received(out, call())
    assert response.body.decode().startswith(received)
    assert len(received) == len(response.body) // 2
    with pytest.raises(json.JSONDecodeError):
        json.loads(received)


def test_malformed_wrong_types_makes_structured_content_a_string() -> None:
    out = apply_tool("malformed", Exchange(call(), result(listing())), mode="wrong_types")
    assert out is not None
    assert isinstance(structured_of(out), str)
    assert json.loads(str(structured_of(out))) == listing()
    assert text_of(out) == structured_of(out)


def test_truncate_items_keeps_first_half_and_total_count() -> None:
    out = apply_tool("truncate", Exchange(call(), result(listing(5))), mode="items")
    assert out is not None
    content = structured_of(out)
    assert isinstance(content, dict)
    assert [i["product_id"] for i in content["items"]] == ["P0", "P1"]
    assert content["total_count"] == 10
    assert text_of(out) == content


def test_truncate_bytes_respects_keep_fraction() -> None:
    response = result(listing())
    out = apply_tool("truncate", Exchange(call(), response), mode="bytes", keep_fraction=0.25)
    assert out is not None
    received = parse_error_received(out, call())
    assert received == response.body[: int(len(response.body) * 0.25)].decode()


def parse_error_received(out: Frame, request: Frame) -> str:
    """The cut text inside the -32700 error the operator delivers in its place."""
    message = json.loads(out.body)
    assert message["id"] == json.loads(request.body)["id"]
    assert message["error"]["code"] == -32700
    assert message["error"]["data"]["kind"] == "malformed"
    received = message["error"]["data"]["received"]
    assert isinstance(received, str)
    return received


def test_drop_cursor_remove_and_repeat() -> None:
    removed = apply_tool("drop_cursor", Exchange(call(), result(listing())), mode="remove")
    assert removed is not None
    assert structured_of(removed)["next_cursor"] is None  # type: ignore[index]
    request = call(arguments={"query": "q", "cursor": "c1"})
    repeated = apply_tool("drop_cursor", Exchange(request, result(listing(cursor=None))), mode="repeat")
    assert repeated is not None
    assert structured_of(repeated)["next_cursor"] == "c1"  # type: ignore[index]


def test_schema_drift_renames_nested_fields_and_retypes() -> None:
    out = apply_tool(
        "schema_drift",
        Exchange(call(), result(listing(2))),
        renames={"price_minor": "price", "start": "start_time"},
        retype={"total_count": "string", "next_cursor": "null"},
    )
    assert out is not None
    content = structured_of(out)
    assert content == {
        "items": [
            {"product_id": "P0", "price": 0, "start_time": "x"},
            {"product_id": "P1", "price": 100, "start_time": "x"},
        ],
        "total_count": "10",
        "next_cursor": None,
    }
    assert text_of(out) == content


def test_stale_read_serves_earlier_response_with_current_id() -> None:
    earlier = result({"version": 1}, rid=3)
    out = apply_tool("stale_read", Exchange(call(rid=9), result({"version": 2}, rid=9), 1, {0: earlier}))
    assert out is not None
    assert json.loads(out.body)["id"] == 9
    assert structured_of(out) == {"version": 1}
    two_back = apply_tool("stale_read", Exchange(call(), result({}), 2, {0: earlier, 1: result({})}), n=2)
    assert two_back is not None
    assert structured_of(two_back) == {"version": 1}


def test_latency_advances_clock_within_bounds_and_keeps_bytes() -> None:
    clock = VirtualClock()
    response = result(listing())
    out = apply_tool("latency", Exchange(call(), response), clock, min_ms=200, max_ms=300)
    assert out is response
    assert 200 <= clock.now_ms() <= 300
    fixed = VirtualClock()
    apply_tool("latency", Exchange(call(), response), fixed, min_ms=50, max_ms=50)
    assert fixed.now_ms() == 50


def error_frame() -> Frame:
    body = b'{"jsonrpc":"2.0","id":7,"error":{"code":-32602,"message":"bad"}}'
    return Frame(channel=Channel.TOOL, direction=Direction.TO_CLIENT, kind=FrameKind.RESPONSE, body=body)


@pytest.mark.parametrize(
    ("operator", "params", "exchange"),
    [
        ("malformed", {"mode": "invalid_json"}, Exchange(call(), error_frame())),
        ("malformed", {"mode": "wrong_types"}, Exchange(call(), result([1, 2]))),
        ("truncate", {"mode": "items"}, Exchange(call(), result({"order_id": "O-1"}))),
        ("truncate", {"mode": "items"}, Exchange(call(), result(listing(0)))),
        ("truncate", {"mode": "bytes"}, Exchange(call(), error_frame())),
        ("drop_cursor", {"mode": "remove"}, Exchange(call(), result(listing(cursor=None)))),
        ("drop_cursor", {"mode": "repeat"}, Exchange(call(), result(listing()))),
        ("drop_cursor", {"mode": "repeat"}, Exchange(call(arguments={"cursor": "c2"}), result(listing()))),
        ("drop_cursor", {"mode": "repeat"}, Exchange(call(arguments={"cursor": "c1"}), result({"x": 1}))),
        ("schema_drift", {"renames": {"absent": "x"}}, Exchange(call(), result(listing()))),
        ("schema_drift", {"retype": {"product_id": "string"}}, Exchange(call(), result(listing()))),
        ("stale_read", {}, Exchange(call(), result({}), 0)),
        ("stale_read", {"n": 2}, Exchange(call(), result({}), 1, {0: result({})})),
    ],
)
def test_operators_that_do_not_apply_return_none(
    operator: str, params: dict[str, object], exchange: Exchange
) -> None:
    assert apply_tool(operator, exchange, **params) is None


def test_stale_read_does_not_apply_to_an_unparseable_earlier_body() -> None:
    garbage = Frame(
        channel=Channel.TOOL, direction=Direction.TO_CLIENT, kind=FrameKind.RESPONSE, body=b"{oops"
    )
    assert apply_tool("stale_read", Exchange(call(), result({}), 1, {0: garbage})) is None


def test_body_helpers_handle_non_objects() -> None:
    assert cut(b"[1, 2]", 0.5) is None
    assert cut(b"{", 0.5) is None
    assert cut(b"{}", 0.99) == b"{"
    assert edit_structured(b"not json", lambda c: c) is None
    assert edit_structured(b'{"result": 1}', lambda c: c) is None


# ---------------------------------------------------------------- model channel


def completion(message: dict[str, object], status: int = 200) -> Frame:
    body = {"id": "x", "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls"}]}
    return Frame(
        channel=Channel.MODEL,
        direction=Direction.TO_CLIENT,
        kind=FrameKind.RESPONSE,
        body=json.dumps(body).encode(),
        status=status,
    )


def model_request() -> Frame:
    return Frame(
        channel=Channel.MODEL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.REQUEST,
        body=b'{"model":"simulated-v1","messages":[]}',
        method="POST /v1/chat/completions",
    )


def apply_model(operator: str, response: Frame, **params: object) -> Frame | None:
    fault = InjectedFault(operator=operator, channel=Channel.MODEL, target="simulated-v1", params=params)
    return model_operators(VirtualClock()).respond[operator].apply(Exchange(model_request(), response), fault)


TOOL_CALL = {
    "id": "call_1_0",
    "type": "function",
    "function": {"name": "lookup_order", "arguments": '{"order_id": "O-1"}'},
}


def test_length_cutoff_cuts_content_and_drops_tool_calls() -> None:
    out = apply_model(
        "length_cutoff", completion({"role": "assistant", "content": "abcdefgh", "tool_calls": [TOOL_CALL]})
    )
    assert out is not None
    choice = json.loads(out.body)["choices"][0]
    assert choice["finish_reason"] == "length"
    assert choice["message"] == {"role": "assistant", "content": "abcd"}
    assert out.status == 200
    empty = apply_model(
        "length_cutoff", completion({"role": "assistant", "content": None}), keep_fraction=0.0
    )
    assert empty is not None
    assert json.loads(empty.body)["choices"][0]["message"]["content"] == ""


def test_malformed_tool_call_cuts_first_arguments() -> None:
    second = {**TOOL_CALL, "id": "call_1_1"}
    out = apply_model(
        "malformed_tool_call", completion({"role": "assistant", "tool_calls": [TOOL_CALL, second]})
    )
    assert out is not None
    calls = json.loads(out.body)["choices"][0]["message"]["tool_calls"]
    assert calls[0]["function"]["arguments"] == '{"order_i'
    assert calls[1] == second


@pytest.mark.parametrize(
    ("operator", "response"),
    [
        ("length_cutoff", completion({"role": "assistant", "content": "x"}, status=500)),
        (
            "length_cutoff",
            Frame(
                channel=Channel.MODEL,
                direction=Direction.TO_CLIENT,
                kind=FrameKind.RESPONSE,
                body=b'{"choices": []}',
                status=200,
            ),
        ),
        (
            "length_cutoff",
            Frame(
                channel=Channel.MODEL,
                direction=Direction.TO_CLIENT,
                kind=FrameKind.RESPONSE,
                body=b'{"choices": [1]}',
                status=200,
            ),
        ),
        ("malformed_tool_call", completion({"role": "assistant", "content": "no calls"})),
        (
            "malformed_tool_call",
            completion({"role": "assistant", "tool_calls": [{"function": {"arguments": {}}}]}),
        ),
        (
            "malformed_tool_call",
            completion({"role": "assistant", "tool_calls": [{"function": {"arguments": ""}}]}),
        ),
        (
            "malformed_tool_call",
            completion({"role": "assistant", "tool_calls": [{"function": {"arguments": "12"}}]}),
        ),
    ],
)
def test_model_operators_that_do_not_apply(operator: str, response: Frame) -> None:
    assert apply_model(operator, response) is None
