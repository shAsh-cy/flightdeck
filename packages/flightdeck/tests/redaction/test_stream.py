"""Redaction of streamed model responses, including secrets split across chunks."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from flightdeck.contracts.config import RedactionConfig
from flightdeck.providers.http import EVENT_STREAM_HEADERS, response_frame
from flightdeck.redaction import Redactor
from flightdeck.redaction.fixtures import KNOWN_SECRETS
from flightdeck.redaction.matcher import SecretMatcher
from flightdeck.redaction.scanner import Scanner
from flightdeck_core.chatstream import assemble, completion_stream, parse_stream
from flightdeck_core.types import Channel, Direction, Frame, FrameKind

REDACTOR = Redactor.from_config(RedactionConfig(), bytes(range(32)))
KEY = KNOWN_SECRETS[0].secret
PLACEHOLDER = REDACTOR.placeholder(KEY)


def completion(content: str | None, arguments: str | None = None) -> dict[str, object]:
    message: dict[str, object] = {"role": "assistant", "content": content}
    if arguments is not None:
        message["tool_calls"] = [
            {"id": "call_0", "type": "function", "function": {"name": "send", "arguments": arguments}}
        ]
    return {"id": "c", "created": 0, "model": "m", "choices": [{"index": 0, "message": message}]}


def streamed(body: bytes) -> Frame:
    return response_frame(200, body, EVENT_STREAM_HEADERS)


def message_of(body: bytes) -> dict[str, object]:
    message = assemble(parse_stream(body))["choices"][0]["message"]  # type: ignore[index]
    assert isinstance(message, dict)
    return message


@pytest.mark.parametrize("piece", [1, 3, 7, 16, 1000])
def test_a_secret_split_across_chunks_is_replaced_where_it_starts(piece: int) -> None:
    text = f"the key is {KEY}, keep it safe"
    body = completion_stream(completion(text), include_usage=False, piece_chars=piece)
    if piece < len(KEY):
        assert KEY.encode() not in body, "no single chunk holds the whole secret"
    redacted = REDACTOR.redact_frame(streamed(body))
    assert message_of(redacted.body)["content"] == f"the key is {PLACEHOLDER}, keep it safe"
    assert KEY[:8].encode() not in redacted.body
    assert redacted.body.endswith(b"data: [DONE]\n\n")


def test_a_secret_split_across_tool_call_argument_chunks_is_replaced() -> None:
    arguments = json.dumps({"to": "ops", "token": KEY})
    body = completion_stream(completion(None, arguments), include_usage=True, piece_chars=5)
    redacted = REDACTOR.redact_frame(streamed(body))
    calls = message_of(redacted.body)["tool_calls"]
    assert isinstance(calls, list)
    assert json.loads(calls[0]["function"]["arguments"]) == {"to": "ops", "token": PLACEHOLDER}


def test_only_the_events_holding_the_secret_are_rewritten() -> None:
    text = "word " * 8 + KEY + " word" * 8
    body = completion_stream(completion(text), include_usage=False, piece_chars=10)
    redacted = REDACTOR.redact_frame(streamed(body)).body
    before, after = body.split(b"\n\n"), redacted.split(b"\n\n")
    assert len(before) == len(after)
    changed = [i for i, (old, new) in enumerate(zip(before, after, strict=True)) if old != new]
    span = range(1 + 40 // 10, 1 + (40 + len(KEY) + 9) // 10 + 1)
    assert set(changed) <= set(span)
    assert changed


def test_a_clean_stream_is_the_same_object() -> None:
    frame = streamed(completion_stream(completion("nothing to hide here"), include_usage=True))
    assert REDACTOR.redact_frame(frame) is frame


def test_secrets_in_comments_and_in_data_that_is_not_json_are_redacted_as_text() -> None:
    body = f': note {KEY}\ndata: {{"choices":[]}}\n\ndata: raw {KEY}\n\ndata: [DONE]\n\n'.encode()
    redacted = REDACTOR.redact_frame(streamed(body)).body
    assert KEY.encode() not in redacted
    assert redacted.count(PLACEHOLDER.encode()) == 2
    assert redacted.endswith(b"data: [DONE]\n\n")


def test_a_secret_hidden_by_a_json_escape_inside_one_chunk_is_found() -> None:
    escaped = json.dumps({"choices": [{"index": 0, "delta": {"content": KEY}}]}, ensure_ascii=True)
    escaped = escaped.replace(KEY[0], f"\\u{ord(KEY[0]):04x}", 1)
    redacted = REDACTOR.redact_frame(streamed(f"data: {escaped}\n\n".encode())).body
    assert message_of(redacted)["content"] == PLACEHOLDER


def test_a_request_is_never_read_as_a_stream() -> None:
    """A client cannot skip JSON decoding of its own request by naming a content type."""
    escaped = json.dumps({"key": KEY}).replace(KEY[0], f"\\u{ord(KEY[0]):04x}", 1).encode()
    request = Frame(
        channel=Channel.MODEL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.REQUEST,
        body=escaped,
        headers=EVENT_STREAM_HEADERS,
    )
    assert json.loads(REDACTOR.redact_frame(request).body) == {"key": PLACEHOLDER}


@settings(max_examples=60, deadline=None)
@given(
    prefix=st.text(alphabet=" abcdefgh.,", max_size=30),
    suffix=st.text(alphabet=" abcdefgh.,", max_size=30),
    piece=st.integers(min_value=1, max_value=12),
    fixture=st.sampled_from(KNOWN_SECRETS),
)
def test_streamed_content_is_redacted_like_the_same_content_not_streamed(
    prefix: str, suffix: str, piece: int, fixture: object
) -> None:
    secret = fixture.secret  # type: ignore[attr-defined]
    text = f"{prefix} {secret} {suffix}"
    body = completion_stream(completion(text), include_usage=False, piece_chars=piece)
    once = REDACTOR.redact_frame(streamed(body))
    assert message_of(once.body)["content"] == REDACTOR.redact_text(text)
    assert REDACTOR.redact_frame(once) is once, "idempotent"


def test_the_scanner_reports_a_secret_split_across_events_and_nothing_once_redacted(
    tmp_path: Path,
) -> None:
    body = completion_stream(completion(f"key {KEY} end"), include_usage=False, piece_chars=4)
    raw, clean = tmp_path / "raw.txt", tmp_path / "clean.txt"
    raw.write_bytes(body)
    clean.write_bytes(REDACTOR.redact_frame(streamed(body)).body)
    scanner = Scanner(SecretMatcher.from_config(RedactionConfig()))
    assert scanner.scan([clean]) == []
    findings = scanner.scan([raw])
    assert [(f.rule, f.pointer) for f in findings] == [(KNOWN_SECRETS[0].rule, "/stream/0/content")]


def test_the_scanner_does_not_report_a_whole_secret_twice(tmp_path: Path) -> None:
    body = completion_stream(completion(f"key {KEY} end"), include_usage=False, piece_chars=1000)
    path = tmp_path / "raw.txt"
    path.write_bytes(body)
    findings = Scanner(SecretMatcher.from_config(RedactionConfig())).scan([path])
    assert [(f.rule, f.pointer) for f in findings] == [(KNOWN_SECRETS[0].rule, "")]


def test_a_secret_split_between_two_different_fields_is_looked_for_in_each_piece_alone() -> None:
    """The limitation stated in docs/THREAT_MODEL.md: runs are joined per delta field, so
    the two halves of a secret in content and in reasoning_content are never joined."""
    half = len(KEY) // 2
    stream = [
        {"choices": [{"index": 0, "delta": {"content": KEY[:half]}}]},
        {"choices": [{"index": 0, "delta": {"reasoning_content": KEY[half:]}}]},
    ]
    body = b"".join(b"data: " + json.dumps(chunk).encode() + b"\n\n" for chunk in stream)
    redacted = REDACTOR.redact_frame(streamed(body))
    pieces = [REDACTOR.redact_text(KEY[:half]), REDACTOR.redact_text(KEY[half:])]
    message = message_of(redacted.body)
    assert [message["content"], message["reasoning_content"]] == pieces
