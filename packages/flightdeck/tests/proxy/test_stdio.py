"""StreamTransport framing and open_stdio over real pipes."""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import AsyncIterator

import pytest

from flightdeck.contracts.errors import InfrastructureError, InputLimitError
from flightdeck.proxy import StreamTransport, open_stdio


def fed(data: bytes, limit: int = 2**16) -> asyncio.StreamReader:
    reader = asyncio.StreamReader(limit=limit)
    reader.feed_data(data)
    reader.feed_eof()
    return reader


class NullWriter:
    def is_closing(self) -> bool:
        return True


async def read_all(transport: StreamTransport) -> list[bytes]:
    messages = []
    while (message := await transport.read_message()) is not None:
        messages.append(message)
    return messages


async def test_messages_are_lines_without_their_newline() -> None:
    transport = StreamTransport(fed(b'{"a":1}\n\xff\xfe raw\r\n\nlast'), NullWriter())  # type: ignore[arg-type]
    assert await read_all(transport) == [b'{"a":1}', b"\xff\xfe raw\r", b"", b"last"]


async def test_overlong_line_is_an_input_limit_error() -> None:
    transport = StreamTransport(fed(b"x" * 100 + b"\n", limit=10), NullWriter())  # type: ignore[arg-type]
    with pytest.raises(InputLimitError):
        await transport.read_message()


@pytest.fixture
async def pipes() -> AsyncIterator[tuple[StreamTransport, int, int]]:
    """A transport whose stdin and stdout are pipes, plus the test's ends of them."""
    in_r, in_w = os.pipe()
    out_r, out_w = os.pipe()
    with os.fdopen(in_r, "rb", buffering=0) as stdin, os.fdopen(out_w, "wb", buffering=0) as stdout:
        transport = await open_stdio(stdin, stdout)
        yield transport, in_w, out_r
        await transport.aclose()
    for fd in (in_w, out_r):
        # A test may already have closed its end.
        with contextlib.suppress(OSError):
            os.close(fd)


async def test_open_stdio_reads_and_writes_exact_bytes(pipes: tuple[StreamTransport, int, int]) -> None:
    transport, in_w, out_r = pipes
    os.write(in_w, b'{"jsonrpc":"2.0", "id":1}\n')
    assert await transport.read_message() == b'{"jsonrpc":"2.0", "id":1}'
    await transport.write_message(b"\x00\xff not json")
    assert os.read(out_r, 100) == b"\x00\xff not json\n"


async def test_close_is_idempotent_and_signals_end_of_stream(pipes: tuple[StreamTransport, int, int]) -> None:
    transport, _, out_r = pipes
    await transport.aclose()
    await transport.aclose()
    assert os.read(out_r, 10) == b""
    assert await transport.read_message() is None


async def test_close_write_leaves_the_reading_side_open(pipes: tuple[StreamTransport, int, int]) -> None:
    transport, in_w, out_r = pipes
    await transport.close_write()
    assert os.read(out_r, 10) == b""
    os.write(in_w, b"still here\n")
    assert await transport.read_message() == b"still here"


async def test_writing_to_a_closed_reader_is_an_infrastructure_error(
    pipes: tuple[StreamTransport, int, int],
) -> None:
    transport, _, out_r = pipes
    os.close(out_r)

    async def flood() -> None:
        for _ in range(100):
            await transport.write_message(b"x" * 65536)

    with pytest.raises(InfrastructureError, match="has closed"):
        await flood()


async def test_close_without_a_reader_closer_only_ends_the_writing_side() -> None:
    """Like a child's stdio: stdout closes with the process, so aclose only closes stdin."""
    out_r, out_w = os.pipe()
    loop = asyncio.get_running_loop()
    write_transport, protocol = await loop.connect_write_pipe(
        lambda: asyncio.StreamReaderProtocol(asyncio.StreamReader()), os.fdopen(out_w, "wb", buffering=0)
    )
    transport = StreamTransport(
        fed(b"pending\n"), asyncio.StreamWriter(write_transport, protocol, None, loop)
    )
    await transport.aclose()
    assert os.read(out_r, 10) == b""
    assert await transport.read_message() == b"pending"
    os.close(out_r)
