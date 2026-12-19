"""Framing beyond the conformance fixtures: frames keep their bytes, HTTP headers are filtered."""

from __future__ import annotations

import json

from hypothesis import given
from hypothesis import strategies as st

from flightdeck_core.framing import (
    FrameInfo,
    classify,
    frame_from_info,
    http_request_frame,
    http_response_frame,
    make_frame,
    request_id_of,
)
from flightdeck_core.types import Channel, Direction, FrameKind

REQUEST = b'{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"add"}}'


def test_make_frame_keeps_the_same_bytes_object() -> None:
    frame = make_frame(Channel.TOOL, Direction.TO_UPSTREAM, REQUEST)
    assert frame.body is REQUEST
    assert frame.kind is FrameKind.REQUEST
    assert frame.method == "tools/call"
    assert frame.headers == ()
    assert frame.faults == ()


def test_responses_have_no_method() -> None:
    frame = make_frame(Channel.TOOL, Direction.TO_CLIENT, b'{"jsonrpc":"2.0","id":4,"result":{}}')
    assert (frame.kind, frame.method, frame.direction) == (FrameKind.RESPONSE, None, Direction.TO_CLIENT)


def test_frame_from_info_does_not_reclassify() -> None:
    info = FrameInfo(FrameKind.NOTIFICATION, "made/up", None, None)
    frame = frame_from_info(Channel.TOOL, Direction.TO_UPSTREAM, b"not json", info)
    assert (frame.kind, frame.method) == (FrameKind.NOTIFICATION, "made/up")


def test_initialize_records_its_handshake_version() -> None:
    info = classify(
        b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}'
    )
    assert info.handshake_version == "2025-06-18"
    assert classify(REQUEST).handshake_version is None


def test_initialize_without_params_still_hints_the_stateful_era() -> None:
    info = classify(b'{"jsonrpc":"2.0","id":1,"method":"initialize"}')
    assert (info.era_hint, info.handshake_version) == ("2025-11-25", None)


def test_meta_that_is_not_an_object_falls_back_without_hint() -> None:
    info = classify(b'{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{"_meta":"x"}}')
    assert (info.kind, info.method, info.id, info.era_hint) == (FrameKind.REQUEST, "tools/list", 2, None)


def test_request_id_of() -> None:
    assert request_id_of(REQUEST) == 4
    assert request_id_of(b'{"id":"a"}') == "a"
    assert request_id_of(b'{"method":"x"}') is None
    assert request_id_of(b"[1]") is None
    assert request_id_of(b"{bad") is None


def test_http_request_frame_filters_and_lowercases_headers() -> None:
    frame = http_request_frame(
        "POST",
        "/v1/chat/completions",
        b"{}",
        [
            ("Content-Type", "application/json"),
            ("Authorization", "Bearer sk-1"),
            ("Cookie", "a=b"),
            ("X-Api-Key", "k"),
            ("MCP-Session-Id", "s1"),
        ],
    )
    assert frame.channel is Channel.MODEL
    assert (frame.direction, frame.kind) == (Direction.TO_UPSTREAM, FrameKind.REQUEST)
    assert frame.method == "POST /v1/chat/completions"
    assert frame.headers == (("content-type", "application/json"), ("mcp-session-id", "s1"))


def test_http_response_frame_carries_status() -> None:
    frame = http_response_frame(
        429, b"{}", {"Retry-After": "2", "Set-Cookie": "x"}.items(), channel=Channel.TOOL
    )
    assert (frame.status, frame.kind, frame.direction) == (429, FrameKind.RESPONSE, Direction.TO_CLIENT)
    assert frame.channel is Channel.TOOL
    assert frame.headers == (("retry-after", "2"),)
    assert frame.method is None


json_ids = st.one_of(st.integers(min_value=-(2**53), max_value=2**53), st.text(max_size=20))
methods = st.text(min_size=1, max_size=30)


@given(message_id=json_ids, method=methods, params=st.dictionaries(st.text(max_size=8), st.integers()))
def test_any_request_classifies_with_its_id_and_method(message_id: object, method: str, params: dict) -> None:
    body = json.dumps({"jsonrpc": "2.0", "id": message_id, "method": method, "params": params}).encode()
    info = classify(body)
    assert (info.kind, info.method, info.id) == (FrameKind.REQUEST, method, message_id)


@given(st.binary(max_size=200))
def test_classify_never_raises(body: bytes) -> None:
    assert classify(body).kind in set(FrameKind)
