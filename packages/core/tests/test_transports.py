"""Byte transports: newline framing, size limit, closing, subprocesses."""

from __future__ import annotations

import asyncio
import os
import sys

import pytest

from flightdeck_core.errors import FramingError, MessageTooLargeError, TransportClosedError
from flightdeck_core.transports import (
    StdioTransport,
    memory_pair,
    open_pipe_transport,
    spawn_stdio,
)


class _Sink:
    """A StreamWriter stand-in that records writes and can be made to fail."""

    def __init__(self, error: Exception | None = None) -> None:
        self.data = bytearray()
        self.error = error
        self.closed = 0

    def writelines(self, chunks: tuple[bytes, ...]) -> None:
        for chunk in chunks:
            self.data += chunk

    async def drain(self) -> None:
        if self.error is not None:
            raise self.error

    def close(self) -> None:
        self.closed += 1

    async def wait_closed(self) -> None:
        if self.error is not None:
            raise self.error


def _reader(data: bytes, chunks: int = 1) -> asyncio.StreamReader:
    reader = asyncio.StreamReader()
    step = max(1, len(data) // chunks)
    for start in range(0, len(data), step):
        reader.feed_data(data[start : start + step])
    reader.feed_eof()
    return reader


async def _read_all(transport: StdioTransport) -> list[bytes]:
    messages = []
    while (message := await transport.read_message()) is not None:
        messages.append(message)
    return messages


def _stdio(data: bytes, chunks: int = 1, limit: int = 1024) -> StdioTransport:
    return StdioTransport(_reader(data, chunks), _Sink(), limit)  # type: ignore[arg-type]


@pytest.mark.parametrize("chunks", [1, 3, 50])
async def test_stdio_splits_lines_and_keeps_bytes(chunks: int) -> None:
    data = b'{"a":1}\n\n{ "b" : 2 }\r\n\xff\xfe\nlast-without-newline'
    messages = await _read_all(_stdio(data, chunks))
    assert messages == [b'{"a":1}', b"", b'{ "b" : 2 }\r', b"\xff\xfe", b"last-without-newline"]


async def test_stdio_end_of_stream_is_sticky() -> None:
    transport = _stdio(b"one\n")
    assert await transport.read_message() == b"one"
    assert await transport.read_message() is None
    assert await transport.read_message() is None


async def test_stdio_accepts_a_message_exactly_at_the_limit() -> None:
    assert await _read_all(_stdio(b"x" * 16 + b"\n", limit=16)) == [b"x" * 16]


async def test_stdio_rejects_a_complete_message_over_the_limit() -> None:
    with pytest.raises(MessageTooLargeError):
        await _read_all(_stdio(b"x" * 17 + b"\n", limit=16))


async def test_stdio_rejects_an_unterminated_message_over_the_limit() -> None:
    reader = asyncio.StreamReader()
    reader.feed_data(b"y" * 40)
    transport = StdioTransport(reader, _Sink(), 16)  # type: ignore[arg-type]
    with pytest.raises(MessageTooLargeError):
        await transport.read_message()


async def test_stdio_write_appends_newline() -> None:
    sink = _Sink()
    transport = StdioTransport(_reader(b""), sink)  # type: ignore[arg-type]
    await transport.write_message(b'{"a":1}')
    await transport.write_message(b"")
    assert bytes(sink.data) == b'{"a":1}\n\n'


async def test_stdio_write_rejects_embedded_newline() -> None:
    transport = StdioTransport(_reader(b""), _Sink())  # type: ignore[arg-type]
    with pytest.raises(FramingError):
        await transport.write_message(b"a\nb")


async def test_stdio_write_after_close_and_broken_pipe() -> None:
    transport = StdioTransport(_reader(b""), _Sink(BrokenPipeError()))  # type: ignore[arg-type]
    with pytest.raises(TransportClosedError):
        await transport.write_message(b"x")
    await transport.aclose()
    await transport.aclose()
    with pytest.raises(TransportClosedError):
        await transport.write_message(b"x")


async def test_stdio_close_is_idempotent() -> None:
    sink = _Sink()
    transport = StdioTransport(_reader(b""), sink)  # type: ignore[arg-type]
    await transport.aclose()
    await transport.aclose()
    assert sink.closed == 1


async def test_memory_pair_delivers_the_same_objects_in_order() -> None:
    left, right = memory_pair()
    first, second = b'{"a":1}', b""
    await left.write_message(first)
    await left.write_message(second)
    assert await right.read_message() is first
    assert await right.read_message() is second
    await right.write_message(b"back")
    assert await left.read_message() == b"back"


async def test_memory_pair_close_ends_both_sides_after_pending_messages() -> None:
    left, right = memory_pair()
    await left.write_message(b"pending")
    await left.aclose()
    await left.aclose()
    assert await right.read_message() == b"pending"
    assert await right.read_message() is None
    assert await right.read_message() is None
    assert await left.read_message() is None
    with pytest.raises(TransportClosedError):
        await left.write_message(b"x")
    with pytest.raises(TransportClosedError):
        await right.write_message(b"x")


async def test_memory_close_wakes_a_waiting_reader() -> None:
    _, right = memory_pair()
    waiting = asyncio.create_task(right.read_message())
    await asyncio.sleep(0)
    await right.aclose()
    assert await waiting is None


async def test_memory_pair_rejects_newlines_like_stdio() -> None:
    left, _ = memory_pair()
    with pytest.raises(FramingError):
        await left.write_message(b"a\nb")


async def test_open_pipe_transport_over_os_pipes() -> None:
    to_transport_r, to_transport_w = os.pipe()
    from_transport_r, from_transport_w = os.pipe()
    with (
        os.fdopen(to_transport_r, "rb", buffering=0) as read_file,
        os.fdopen(from_transport_w, "wb", buffering=0) as write_file,
    ):
        transport = await open_pipe_transport(read_file, write_file)
        os.write(to_transport_w, b'{"in":1}\n')
        os.close(to_transport_w)
        assert await transport.read_message() == b'{"in":1}'
        assert await transport.read_message() is None
        await transport.write_message(b'{"out":2}')
        assert os.read(from_transport_r, 100) == b'{"out":2}\n'
        await transport.aclose()
    os.close(from_transport_r)


async def test_spawn_stdio_echo_without_inherited_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FLIGHTDECK_PARENT_ONLY", "leak")
    script = (
        "import os, sys\n"
        "sys.stdout.write(repr(sorted(k for k in os.environ if k.startswith('FLIGHTDECK'))) + '\\n')\n"
        "sys.stdout.write(os.getcwd() + '\\n'); sys.stdout.flush()\n"
        "for line in sys.stdin:\n"
        "    sys.stdout.write(line.upper()); sys.stdout.flush()\n"
    )
    transport, child = await spawn_stdio(
        [sys.executable, "-I", "-c", script], {"FLIGHTDECK_CHILD": "1"}, cwd="/", preexec_fn=None
    )
    assert child.pid > 0
    assert await transport.read_message() == b"['FLIGHTDECK_CHILD']"
    assert await transport.read_message() == b"/"
    await transport.write_message(b'{"x":"abc"}')
    assert await transport.read_message() == b'{"X":"ABC"}'
    await transport.aclose()
    assert await transport.read_message() is None
    assert await child.wait() == 0
    assert child.returncode == 0
    child.kill()


async def test_spawn_stdio_kill() -> None:
    transport, child = await spawn_stdio(
        [sys.executable, "-I", "-c", "import time; time.sleep(60)"], {}, cwd=None
    )
    assert child.returncode is None
    child.kill()
    assert await child.wait() != 0
    await transport.aclose()


async def test_spawn_stdio_requires_a_program() -> None:
    with pytest.raises(ValueError, match="argv"):
        await spawn_stdio([], {}, cwd=None)
