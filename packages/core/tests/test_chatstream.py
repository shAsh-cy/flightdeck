"""Streamed chat completions: splitting, parsing, editing and assembling event streams."""

from __future__ import annotations

import json

from hypothesis import given, settings
from hypothesis import strategies as st

from flightdeck_core.chatstream import (
    DONE,
    asks_to_stream,
    assemble,
    completion_stream,
    encode_stream,
    is_event_stream,
    keep_window,
    parse_stream,
    split_events,
    stream_usage,
    text_runs,
    wants_usage,
)

USAGE = {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}


def completion(content: str | None, calls: list[tuple[str, str]], finish: str = "stop") -> dict[str, object]:
    message: dict[str, object] = {"role": "assistant", "content": content}
    if calls:
        message["tool_calls"] = [
            {"id": f"call_{i}", "type": "function", "function": {"name": name, "arguments": arguments}}
            for i, (name, arguments) in enumerate(calls)
        ]
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 5,
        "model": "m",
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": USAGE,
    }


def chunks(body: bytes) -> list[object]:
    """Each event's data, decoded: what an OpenAI-compatible client reads."""
    out: list[object] = []
    for event in body.split(b"\n\n"):
        if event:
            assert event.startswith(b"data: ")
            data = event[len(b"data: ") :].decode()
            out.append(data if data == DONE else json.loads(data))
    return out


def test_a_built_stream_has_the_openai_chunk_shape() -> None:
    body = completion_stream(completion("hello there", [("lookup", '{"id":"o-1"}')]), include_usage=True)
    assert body.endswith(b"data: [DONE]\n\n")
    decoded = chunks(body)
    assert decoded[-1] == DONE
    for chunk in decoded[:-1]:
        assert isinstance(chunk, dict)
        assert (chunk["object"], chunk["id"], chunk["model"], chunk["created"]) == (
            "chat.completion.chunk",
            "chatcmpl-1",
            "m",
            5,
        )
        assert "usage" in chunk
    first, usage = decoded[0], decoded[-2]
    assert isinstance(first, dict)
    assert isinstance(usage, dict)
    assert first["choices"][0]["delta"] == {"role": "assistant", "content": ""}
    assert (usage["choices"], usage["usage"]) == ([], USAGE)
    call = [
        c
        for c in decoded[:-1]
        if isinstance(c, dict) and c["choices"] and "tool_calls" in c["choices"][0]["delta"]
    ]
    assert call[0]["choices"][0]["delta"]["tool_calls"][0] == {
        "index": 0,
        "id": "call_0",
        "type": "function",
        "function": {"name": "lookup", "arguments": ""},
    }


def test_without_include_usage_there_is_no_usage_chunk_and_no_usage_member() -> None:
    body = completion_stream(completion("hi", []), include_usage=False)
    decoded = chunks(body)
    assert all("usage" not in chunk for chunk in decoded[:-1] if isinstance(chunk, dict))
    assert stream_usage(parse_stream(body)) is None


@settings(deadline=None)
@given(
    content=st.one_of(st.none(), st.text(max_size=80)),
    calls=st.lists(st.tuples(st.text(min_size=1, max_size=10), st.text(max_size=60)), max_size=3),
    piece=st.integers(min_value=1, max_value=20),
    usage=st.booleans(),
)
def test_assembling_a_built_stream_gives_back_the_completion(
    content: str | None, calls: list[tuple[str, str]], piece: int, usage: bool
) -> None:
    original = completion(content, calls, "tool_calls" if calls else "stop")
    body = completion_stream(original, include_usage=usage, piece_chars=piece)
    events = parse_stream(body)
    assembled = assemble(events)
    message = assembled["choices"][0]["message"]  # type: ignore[index]
    expected = original["choices"][0]["message"]  # type: ignore[index]
    assert message["content"] == ("" if content == "" else content)
    assert message.get("tool_calls") == expected.get("tool_calls")
    assert assembled["choices"][0]["finish_reason"] == ("tool_calls" if calls else "stop")  # type: ignore[index]
    assert (assembled["id"], assembled["object"], assembled["model"]) == (
        "chatcmpl-1",
        "chat.completion",
        "m",
    )
    assert stream_usage(events) == ((11, 7) if usage else None)
    assert encode_stream(events) == body


@settings(deadline=None)
@given(st.binary(max_size=300))
def test_splitting_never_changes_a_byte(body: bytes) -> None:
    assert b"".join(split_events(body)) == body
    assert encode_stream(parse_stream(body)) == body


def test_events_are_cut_after_blank_lines_of_any_line_ending() -> None:
    body = b"data: 1\n\ndata: 2\r\n\r\ndata: 3\r\rdata: 4"
    assert split_events(body) == [b"data: 1\n\n", b"data: 2\r\n\r\n", b"data: 3\r\r", b"data: 4"]
    events = parse_stream(body)
    assert [event.data for event in events] == ["1", "2", "3", "4"]
    assert [event.complete for event in events] == [True, True, True, False]


def test_data_lines_join_and_other_lines_are_kept() -> None:
    body = b': keep-alive\nevent: chunk\ndata:{"a":\ndata: 1}\n\n'
    [event] = parse_stream(body)
    assert event.data == '{"a":\n1}'
    assert event.chunk == {"a": 1}
    event.chunk["a"] = 2
    event.edited = True
    assert encode_stream([event]) == b': keep-alive\nevent: chunk\ndata: {"a":2}\n\n'


def test_events_that_are_not_json_objects_have_no_chunk() -> None:
    body = b"data: [DONE]\n\ndata: [1]\n\ndata: {\n\n: comment\n\ndata: \xff\n\n"
    events = parse_stream(body)
    assert [event.chunk for event in events] == [None] * 5
    assert [event.data for event in events] == [DONE, "[1]", "{", None, None]
    events[3].lines[0] = b": other\n"
    events[3].edited = True
    assert encode_stream(events) == body.replace(b": comment", b": other")


def test_text_runs_follow_content_reasoning_and_tool_calls_but_not_role() -> None:
    stream = [
        {"choices": [{"index": 0, "delta": {"role": "assistant", "content": "ab"}}]},
        {"choices": [{"index": 0, "delta": {"reasoning_content": "think"}}]},
        {
            "choices": [
                {"delta": {"content": "cd", "tool_calls": [{"function": {"name": "f", "arguments": "{"}}]}}
            ]
        },
        {
            "choices": [
                {"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": "}"}}, "x"]}}
            ]
        },
        {
            "choices": [
                {"index": 1, "delta": {"content": "other"}},
                "not a choice",
                {"index": 2, "delta": "x"},
            ]
        },
        {"choices": "none"},
    ]
    body = b"".join(b"data: " + json.dumps(c).encode() + b"\n\n" for c in stream)
    runs = text_runs(parse_stream(body))
    joined = {key: "".join(f.text for f in fragments) for key, fragments in runs.items()}
    assert joined == {
        (0, "content"): "abcd",
        (0, "reasoning_content"): "think",
        (0, "tool_calls", 0, "name"): "f",
        (0, "tool_calls", 0, "arguments"): "{}",
        (1, "content"): "other",
    }


def test_keep_window_rewrites_fragments_to_a_span_of_their_text() -> None:
    body = completion_stream(completion("0123456789abcdef", []), include_usage=False, piece_chars=3)
    events = parse_stream(body)
    fragments = text_runs(events)[0, "content"]
    keep_window(fragments, 2, 8)
    assert "".join(fragment.text for fragment in fragments) == "234567"
    reread = assemble(parse_stream(encode_stream(events)))
    assert reread["choices"][0]["message"]["content"] == "234567"  # type: ignore[index]
    untouched = [event for event in events if not event.edited]
    assert untouched, "events outside the window keep their bytes"


def test_assemble_joins_tool_calls_by_index_and_keeps_the_last_finish_reason_and_error() -> None:
    stream = [
        {"id": "a", "created": 1, "model": "m", "choices": [{"index": 0, "delta": {"role": "assistant"}}]},
        {
            "choices": [
                {"index": 0, "delta": {"tool_calls": [{"index": 1, "id": "c1", "function": {"name": "g"}}]}}
            ]
        },
        {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": "c0", "type": "function"}]}}]},
        {
            "choices": [
                {"index": 0, "delta": {"tool_calls": [{"index": 1, "function": {"arguments": "{}"}}, 3]}}
            ]
        },
        {"choices": [{"index": 0, "delta": None, "finish_reason": "tool_calls"}]},
        {"error": {"message": "upstream failed"}, "usage": None},
    ]
    body = b"".join(b"data: " + json.dumps(c).encode() + b"\n\n" for c in stream) + b"data: [DONE]\n\n"
    assembled = assemble(parse_stream(body))
    assert assembled == {
        "id": "a",
        "created": 1,
        "model": "m",
        "object": "chat.completion",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {"id": "c1", "type": "function", "function": {"name": "g", "arguments": "{}"}},
                        {"id": "c0", "type": "function", "function": {"name": "", "arguments": ""}},
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
        "error": {"message": "upstream failed"},
    }


def test_an_empty_stream_assembles_to_a_completion_without_choices() -> None:
    assert assemble(parse_stream(b"")) == {"object": "chat.completion", "choices": []}


def test_usage_needs_integer_counts() -> None:
    def usage_of(usage: object) -> tuple[int, int] | None:
        return stream_usage(
            parse_stream(b"data: " + json.dumps({"choices": [], "usage": usage}).encode() + b"\n\n")
        )

    assert usage_of({"prompt_tokens": 2, "completion_tokens": 3}) == (2, 3)
    assert usage_of({"prompt_tokens": True, "completion_tokens": 3}) is None
    assert usage_of({"prompt_tokens": 2}) is None
    assert usage_of("lots") is None


def test_a_request_streams_only_when_stream_is_true() -> None:
    assert asks_to_stream(b'{"model":"m","stream":true}')
    for body in (b'{"stream":false}', b'{"stream":"yes"}', b'{"stream":1}', b"{}", b"[true]", b"not json"):
        assert not asks_to_stream(body)


def test_usage_is_wanted_only_with_include_usage_true() -> None:
    assert wants_usage({"stream_options": {"include_usage": True}})
    assert not wants_usage({"stream_options": {"include_usage": "yes"}})
    assert not wants_usage({"stream_options": True})
    assert not wants_usage({})


def test_event_stream_is_named_by_the_content_type_header() -> None:
    assert is_event_stream((("Content-Type", "text/event-stream; charset=utf-8"),))
    assert not is_event_stream((("content-type", "application/json"), ("x", "text/event-stream")))
    assert not is_event_stream(())
