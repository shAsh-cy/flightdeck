"""Server-sent events: the WHATWG line and field rules, on bytes, and the encoder."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from flightdeck_core.errors import FramingError, MessageTooLargeError
from flightdeck_core.sse import SseDecoder, SseEvent, encode_event

LIMIT = 1024


def decode(*chunks: bytes) -> list[SseEvent]:
    decoder = SseDecoder(LIMIT)
    events = [event for chunk in chunks for event in decoder.feed(chunk)]
    return events + decoder.finish()


def test_a_message_event_keeps_its_data_bytes() -> None:
    body = b'{"jsonrpc":"2.0","id":1,"result":{"text":"caf\xc3\xa9"}}'
    assert decode(b"event: message\ndata: " + body + b"\n\n") == [SseEvent(body)]


@pytest.mark.parametrize("newline", [b"\n", b"\r\n", b"\r"])
def test_every_line_ending_ends_a_line(newline: bytes) -> None:
    stream = newline.join([b"data: a", b"data: b", b"", b"event: other", b"data:c", b"", b""])
    assert decode(stream) == [SseEvent(b"a\nb"), SseEvent(b"c", "other")]


def test_a_crlf_split_between_chunks_is_one_line_ending() -> None:
    assert decode(b"data: a\r", b"\n\r", b"\n") == [SseEvent(b"a")]
    # A CR as the very last byte still ends its line at the end of the stream.
    assert decode(b"data: a\n\r") == [SseEvent(b"a")]


def test_bytes_split_anywhere_decode_the_same() -> None:
    stream = b'id: 7\nevent: message\ndata: {"a":1}\n\n: comment\ndata: x\n\n'
    whole = decode(stream)
    for cut in range(1, len(stream)):
        assert decode(stream[:cut], stream[cut:]) == whole
    assert whole == [SseEvent(b'{"a":1}', "message", "7"), SseEvent(b"x", "message", "7")]


def test_a_byte_order_mark_is_dropped_once_even_when_split() -> None:
    assert decode(b"\xef\xbb", b"\xbfdata: a\n\n") == [SseEvent(b"a")]
    assert decode(b"\xef", b"\xbb\xbfdata: a\n\n") == [SseEvent(b"a")]
    assert decode(b"data: \xef\xbb\xbf\n\n") == [SseEvent(b"\xef\xbb\xbf")]


def test_fields_follow_the_rules() -> None:
    stream = b"data\n\ndata:no space\ndata:  two\n\nid: a\x00b\nretry: 10\nfoo: bar\ndata: z\n\n"
    assert decode(stream) == [SseEvent(b""), SseEvent(b"no space\n two"), SseEvent(b"z")]


def test_events_without_data_and_unfinished_events_are_not_dispatched() -> None:
    assert decode(b"id: 1\n\n: just a comment\n\nevent: x\n\ndata: cut") == []


def test_long_lines_and_long_events_are_refused() -> None:
    with pytest.raises(MessageTooLargeError):
        decode(b"data: " + b"x" * LIMIT)
    with pytest.raises(MessageTooLargeError):
        decode(b"".join(b"data: " + b"y" * 200 + b"\n" for _ in range(6)))


def test_the_encoder_writes_one_data_line_per_line() -> None:
    assert encode_event(b"a\nb") == b"event: message\ndata: a\ndata: b\n\n"
    with pytest.raises(FramingError):
        encode_event(b"a\rb")


@given(st.binary().filter(lambda data: b"\r" not in data), st.integers(min_value=1, max_value=7))
def test_decoding_an_encoded_event_gives_back_the_same_bytes(data: bytes, step: int) -> None:
    encoded = encode_event(data)
    chunks = [encoded[i : i + step] for i in range(0, len(encoded), step)]
    decoder = SseDecoder(1 << 20)
    events = [event for chunk in chunks for event in decoder.feed(chunk)]
    assert events == [SseEvent(data)]
