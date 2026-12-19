"""Line-framed MCP stdio over asyncio streams.

A message is one line without its trailing newline (docs/contracts/interceptor.md
section 1.1). Bytes are never decoded here, so what is written is exactly what
was read (I10).
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable
from typing import BinaryIO

from flightdeck.contracts.errors import InfrastructureError, InputLimitError
from flightdeck.proxy.child import MAX_MESSAGE_BYTES

__all__ = ["StreamTransport", "open_stdio"]


class StreamTransport:
    """Implements flightdeck_core.types.Transport over a reader and a writer.

    The two directions are separate pipes. ``close_write`` closes only the writing
    side: for a child process that is its stdin, and its stdout stays readable
    until the child has written its last response. ``aclose`` closes both, when
    the reading side has a ``close_reader`` (a child's stdout closes with the
    process instead).
    """

    __slots__ = ("_close_reader", "_reader", "_writer")

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        close_reader: Callable[[], None] | None = None,
    ) -> None:
        self._reader = reader
        self._writer = writer
        self._close_reader = close_reader

    async def read_message(self) -> bytes | None:
        try:
            line = await self._reader.readline()
        except ValueError as exc:
            raise InputLimitError(f"stdio message longer than {MAX_MESSAGE_BYTES} bytes") from exc
        if not line:
            return None
        return line[:-1] if line.endswith(b"\n") else line

    async def write_message(self, message: bytes) -> None:
        self._writer.writelines((message, b"\n"))
        try:
            await self._writer.drain()
        except ConnectionError as exc:
            raise InfrastructureError("the other end of the stdio stream has closed") from exc

    async def close_write(self) -> None:
        """Send end of stream to the reader on the other side. Idempotent."""
        if self._writer.is_closing():
            return
        self._writer.close()
        try:
            await self._writer.wait_closed()
        except ConnectionError:
            # The reader went away first; the stream is closed either way.
            return

    async def aclose(self) -> None:
        if self._close_reader is not None:
            self._close_reader()
        await self.close_write()


async def open_stdio(stdin: BinaryIO | None = None, stdout: BinaryIO | None = None) -> StreamTransport:
    """A transport over the proxy's own stdin and stdout (or the given pipes)."""
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=MAX_MESSAGE_BYTES)
    read_transport, _ = await loop.connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), stdin or sys.stdin.buffer
    )
    # StreamReaderProtocol, not FlowControlMixin: only the former can tell
    # StreamWriter.wait_closed when the pipe has closed.
    write_transport, protocol = await loop.connect_write_pipe(
        lambda: asyncio.StreamReaderProtocol(asyncio.StreamReader()), stdout or sys.stdout.buffer
    )
    writer = asyncio.StreamWriter(write_transport, protocol, None, loop)
    return StreamTransport(reader, writer, read_transport.close)
