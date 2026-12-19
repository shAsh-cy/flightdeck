"""Byte transports: whole messages in and out, never parsed or re-encoded.

All transports here frame MCP stdio style: one message per line, separated by
``\\n``, and a message never contains ``\\n``. The in-memory pair enforces the
same rule so that in-process tests cannot send what real stdio could not carry.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import Callable, Mapping
from typing import IO, Final

from flightdeck_core.errors import FramingError, MessageTooLargeError, TransportClosedError
from flightdeck_core.types import Transport

__all__ = [
    "MAX_MESSAGE_BYTES",
    "ChildProcess",
    "StdioTransport",
    "memory_pair",
    "open_pipe_transport",
    "spawn_stdio",
]

MAX_MESSAGE_BYTES: Final = 16 * 1024 * 1024
"""Largest message a StdioTransport accepts, excluding its newline."""

_CHUNK: Final = 64 * 1024
_NEWLINE: Final = b"\n"


def _check_message(message: bytes) -> None:
    if _NEWLINE in message:
        raise FramingError("a message must not contain a newline")


class StdioTransport:
    """Newline-framed messages over an asyncio StreamReader and StreamWriter.

    Buffers reads itself rather than using ``readuntil`` so the size limit does
    not depend on how the caller created the StreamReader. A final line without
    a newline is still delivered at end of stream: a stdio server iterating its
    input would have processed it too.
    """

    __slots__ = ("_buffer", "_closed", "_eof", "_limit", "_reader", "_scan", "_writer")

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        max_message_bytes: int = MAX_MESSAGE_BYTES,
    ) -> None:
        self._reader = reader
        self._writer = writer
        self._limit = max_message_bytes
        self._buffer = bytearray()
        self._scan = 0
        self._eof = False
        self._closed = False

    def _take_line(self) -> bytes | None:
        end = self._buffer.find(_NEWLINE, self._scan)
        if end < 0:
            self._scan = len(self._buffer)
            if self._scan > self._limit:
                raise MessageTooLargeError(f"no newline within {self._limit} bytes")
            return None
        if end > self._limit:
            raise MessageTooLargeError(f"message of {end} bytes exceeds {self._limit}")
        message = bytes(self._buffer[:end])
        del self._buffer[: end + 1]
        self._scan = 0
        return message

    def _take_rest(self) -> bytes | None:
        if not self._buffer:
            return None
        rest = bytes(self._buffer)
        self._buffer.clear()
        return rest

    async def read_message(self) -> bytes | None:
        """Return the next line without its newline, or None at end of stream."""
        while True:
            message = self._take_line()
            if message is not None:
                return message
            if self._eof:
                return self._take_rest()
            chunk = await self._reader.read(_CHUNK)
            if chunk:
                self._buffer += chunk
            else:
                self._eof = True

    async def write_message(self, message: bytes) -> None:
        """Write ``message`` followed by a newline and wait until it is flushed."""
        _check_message(message)
        if self._closed:
            raise TransportClosedError("transport is closed")
        try:
            self._writer.writelines((message, _NEWLINE))
            await self._writer.drain()
        except ConnectionError as exc:
            raise TransportClosedError("the reading end went away") from exc

    async def aclose(self) -> None:
        """Close the writing side. Idempotent; the reading side ends with its peer."""
        if self._closed:
            return
        self._closed = True
        self._writer.close()
        # The peer may already be gone; closing is best effort by design.
        with contextlib.suppress(ConnectionError):
            await self._writer.wait_closed()


class _MemoryTransport:
    """One end of an in-memory pair. Messages are passed as the same bytes objects."""

    __slots__ = ("_closed", "_eof", "_inbox", "peer")

    def __init__(self) -> None:
        self._inbox: asyncio.Queue[bytes | None] = asyncio.Queue()
        self._closed = False
        self._eof = False
        self.peer: _MemoryTransport | None = None

    def _deliver(self, message: bytes | None) -> None:
        self._inbox.put_nowait(message)

    async def read_message(self) -> bytes | None:
        if self._eof:
            return None
        message = await self._inbox.get()
        if message is None:
            self._eof = True
        return message

    async def write_message(self, message: bytes) -> None:
        _check_message(message)
        peer = self.peer
        if self._closed or peer is None or peer._closed:
            raise TransportClosedError("in-memory transport is closed")
        peer._deliver(message)

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._deliver(None)
        if self.peer is not None:
            self.peer._deliver(None)


def memory_pair() -> tuple[Transport, Transport]:
    """Two connected in-memory transports: what one writes, the other reads.

    Closing either end ends the stream for both after already written messages
    have been read.
    """
    left, right = _MemoryTransport(), _MemoryTransport()
    left.peer, right.peer = right, left
    return left, right


async def open_pipe_transport(
    read_file: IO[bytes], write_file: IO[bytes], max_message_bytes: int = MAX_MESSAGE_BYTES
) -> StdioTransport:
    """A StdioTransport over two pipe file objects, for example this process's stdin and stdout."""
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(loop=loop)
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader, loop=loop), read_file)
    write_transport, write_protocol = await loop.connect_write_pipe(
        lambda: asyncio.StreamReaderProtocol(asyncio.StreamReader(loop=loop), loop=loop), write_file
    )
    writer = asyncio.StreamWriter(write_transport, write_protocol, None, loop)
    return StdioTransport(reader, writer, max_message_bytes)


class ChildProcess:
    """Handle to a process started by spawn_stdio."""

    __slots__ = ("_process",)

    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self._process = process

    @property
    def pid(self) -> int:
        return self._process.pid

    @property
    def returncode(self) -> int | None:
        return self._process.returncode

    async def wait(self) -> int:
        """Wait for the process to exit and return its exit status."""
        return await self._process.wait()

    def kill(self) -> None:
        """Send SIGKILL. Does nothing if the process has already exited."""
        with contextlib.suppress(ProcessLookupError):
            self._process.kill()


async def spawn_stdio(
    argv: list[str],
    env: Mapping[str, str],
    cwd: str | os.PathLike[str] | None,
    preexec_fn: Callable[[], object] | None = None,
) -> tuple[StdioTransport, ChildProcess]:
    """Start ``argv`` without a shell and talk to it over its stdin and stdout.

    ``env`` is the complete environment of the child: nothing is inherited, so
    secrets in the parent environment never reach a tool server by accident.
    The child's stderr is inherited for diagnostics.
    """
    if not argv:
        raise ValueError("argv must name a program")
    process = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        env=dict(env),
        cwd=cwd,
        preexec_fn=preexec_fn,
    )
    if process.stdout is None or process.stdin is None:  # pragma: no cover - PIPE always creates both
        raise TransportClosedError("child process has no pipes")
    return StdioTransport(process.stdout, process.stdin), ChildProcess(process)
