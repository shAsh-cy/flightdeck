"""Model-channel post-commit operators on streamed responses (docs/FAULTS.md section 5.1).

Each operator must leave a well-formed event stream whose assembled completion has
exactly the fault the operator gives a non-streamed response.
"""

from __future__ import annotations

import json

import pytest

from flightdeck.canonical.clock import VirtualClock
from flightdeck.faults.model_ops import model_operators
from flightdeck.faults.operators import Exchange
from flightdeck.providers.http import EVENT_STREAM_HEADERS, JSON_HEADERS, response_frame
from flightdeck_core.chatstream import assemble, completion_stream, parse_stream
from flightdeck_core.types import Channel, Direction, Frame, FrameKind, InjectedFault

USAGE = {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}
CALLS = [
    {"id": "call_0", "type": "function", "function": {"name": "lookup", "arguments": '{"order_id": "O-1"}'}},
    {"id": "call_1", "type": "function", "function": {"name": "email", "arguments": '{"to": "a@b.c"}'}},
]


def completion(content: str | None, calls: list[dict[str, object]] | None = None) -> dict[str, object]:
    message: dict[str, object] = {"role": "assistant", "content": content}
    if calls:
        message["tool_calls"] = calls
    finish = "tool_calls" if calls else "stop"
    return {
        "id": "x",
        "created": 0,
        "model": "m",
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": USAGE,
    }


def streamed(body: dict[str, object], piece: int = 3) -> Frame:
    return response_frame(
        200, completion_stream(body, include_usage=True, piece_chars=piece), EVENT_STREAM_HEADERS
    )


def plain(body: dict[str, object]) -> Frame:
    return response_frame(200, json.dumps(body).encode(), JSON_HEADERS)


def apply(operator: str, response: Frame, **params: object) -> Frame | None:
    defaults: dict[str, object] = {"keep_fraction": 0.5} if operator == "length_cutoff" else {}
    fault = InjectedFault(operator=operator, channel=Channel.MODEL, target="m", params={**defaults, **params})
    request = Frame(
        channel=Channel.MODEL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.REQUEST,
        body=b'{"model":"m","stream":true}',
        method="POST /v1/chat/completions",
    )
    return model_operators(VirtualClock()).respond[operator].apply(Exchange(request, response), fault)


def well_formed(body: bytes) -> list[object]:
    """The data of every event, decoded; fails unless each is JSON and the last is [DONE]."""
    events = [event for event in body.split(b"\n\n") if event]
    assert events[-1] == b"data: [DONE]"
    return [json.loads(event.removeprefix(b"data: ")) for event in events[:-1]]


def first_choice(body: bytes, frame: Frame) -> dict[str, object]:
    if frame.headers == EVENT_STREAM_HEADERS:
        choice = assemble(parse_stream(body))["choices"][0]  # type: ignore[index]
    else:
        choice = json.loads(body)["choices"][0]
    assert isinstance(choice, dict)
    message = choice["message"]
    return {
        "content": message.get("content") or "",
        "tool_calls": message.get("tool_calls"),
        "finish_reason": choice["finish_reason"],
    }


@pytest.mark.parametrize("keep", [0.0, 0.3, 0.5, 0.99])
@pytest.mark.parametrize("calls", [None, CALLS])
def test_length_cutoff_on_a_stream_gives_the_same_completion_as_without_streaming(
    keep: float, calls: list[dict[str, object]] | None
) -> None:
    body = completion("the order O-1 was refunded in full", calls)
    stream, whole = streamed(body), plain(body)
    out_stream = apply("length_cutoff", stream, keep_fraction=keep)
    out_whole = apply("length_cutoff", whole, keep_fraction=keep)
    assert out_stream is not None
    assert out_whole is not None
    chunks = well_formed(out_stream.body)
    assert len(chunks) == len(well_formed(stream.body)), "no event is added or removed"
    assert first_choice(out_stream.body, out_stream) == first_choice(out_whole.body, out_whole)
    assert first_choice(out_stream.body, out_stream)["finish_reason"] == "length"
    assert chunks[-1] == {
        "id": "x",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "m",
        "choices": [],
        "usage": USAGE,
    }
    assert out_stream.headers == EVENT_STREAM_HEADERS


def test_length_cutoff_on_a_stream_without_a_finish_reason_marks_the_last_chunk() -> None:
    body = completion_stream(completion("abcdefgh"), include_usage=False, piece_chars=2)
    events = body.split(b"\n\n")
    cut = b"\n\n".join(events[:3]) + b"\n\n"  # role and two content chunks, no finish, no [DONE]
    out = apply("length_cutoff", response_frame(200, cut, EVENT_STREAM_HEADERS))
    assert out is not None
    assembled = assemble(parse_stream(out.body))
    assert assembled["choices"] == [
        {"index": 0, "message": {"role": "assistant", "content": "ab"}, "finish_reason": "length"}
    ]


@pytest.mark.parametrize("piece", [1, 4, 100])
def test_malformed_tool_call_on_a_stream_cuts_the_first_calls_arguments(piece: int) -> None:
    body = completion(None, CALLS)
    out = apply("malformed_tool_call", streamed(body, piece))
    whole = apply("malformed_tool_call", plain(body))
    assert out is not None
    assert whole is not None
    well_formed(out.body)
    calls = first_choice(out.body, out)["tool_calls"]
    assert calls == first_choice(whole.body, whole)["tool_calls"]
    assert isinstance(calls, list)
    assert calls[0]["function"]["arguments"] == '{"order_i'
    assert calls[1] == CALLS[1]


def test_malformed_tool_call_on_a_stream_drops_leading_whitespace_as_without_streaming() -> None:
    padded = [{**CALLS[0], "function": {"name": "lookup", "arguments": '   {"a": 12345}'}}]
    out = apply("malformed_tool_call", streamed(completion(None, padded), 2))
    whole = apply("malformed_tool_call", plain(completion(None, padded)))
    assert out is not None
    assert whole is not None
    assert first_choice(out.body, out)["tool_calls"] == first_choice(whole.body, whole)["tool_calls"]


@pytest.mark.parametrize(
    ("operator", "response"),
    [
        ("length_cutoff", response_frame(500, b"data: {}\n\n", EVENT_STREAM_HEADERS)),
        (
            "length_cutoff",
            response_frame(200, b'data: {"choices":[],"usage":{}}\n\ndata: [DONE]\n\n', EVENT_STREAM_HEADERS),
        ),
        ("malformed_tool_call", streamed(completion("no calls"))),
        (
            "malformed_tool_call",
            streamed(completion(None, [{**CALLS[0], "function": {"name": "f", "arguments": "12"}}])),
        ),
    ],
)
def test_stream_operators_that_do_not_apply(operator: str, response: Frame) -> None:
    assert apply(operator, response) is None
