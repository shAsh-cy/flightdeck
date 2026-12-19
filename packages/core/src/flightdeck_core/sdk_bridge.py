"""Run the MCP Python SDK's client and servers over flightdeck-core byte transports.

The SDK's stdio transports read and write one JSON message per line. The
functions here do the same over a core Transport, using the SDK's own parse and
serialise calls, so the bytes on a core transport are the bytes the SDK would
put on a real pipe. ``serve`` replicates the reader and writer loops of
``mcp.server.stdio.stdio_server`` instead of wrapping pipe descriptors in
``anyio.AsyncFile``: AsyncFile runs every read and write in a worker thread,
and the loops are short enough to mirror exactly.

Private SDK names are used on purpose (``_parse_line``, ``_malformed``,
``_context_streams``, ``MCPServer._lowlevel_server``): they are the code the
SDK's stdio path runs, and the SDK itself reaches ``_lowlevel_server`` the same
way. Verified against mcp 2.4.0; the end-to-end tests fail if they move.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from types import TracebackType
from typing import Any

import anyio
import mcp_types
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream
from mcp.client._transport import TransportStreams
from mcp.client.stdio import _parse_line
from mcp.server._malformed import check_request_id, error_reply
from mcp.server.lowlevel import Server
from mcp.server.mcpserver import MCPServer
from mcp.shared._context_streams import ContextReceiveStream, ContextSendStream, create_context_streams
from mcp.shared.message import SessionMessage
from pydantic import ValidationError

from flightdeck_core.errors import TransportClosedError
from flightdeck_core.types import Transport

__all__ = ["ClientTransport", "serve"]

_ENCODING = "utf-8"
# The SDK stdio transports decode what they read with errors="replace" and encode
# what they write strictly; both are mirrored here.
_READ_ERRORS = "replace"

_STREAM_GONE = (anyio.ClosedResourceError, anyio.BrokenResourceError)


def _encode(message: SessionMessage) -> bytes:
    """Serialise exactly as mcp.client.stdio and mcp.server.stdio do, without the newline."""
    return message.message.model_dump_json(by_alias=True, exclude_unset=True).encode(_ENCODING)


async def _client_reads(core: Transport, sender: MemoryObjectSendStream[SessionMessage | Exception]) -> None:
    async with sender:
        while (body := await core.read_message()) is not None:
            try:
                await sender.send(_parse_line(body.decode(_ENCODING, errors=_READ_ERRORS)))
            except _STREAM_GONE:
                return


async def _client_writes(
    core: Transport,
    receiver: MemoryObjectReceiveStream[SessionMessage],
    sender: MemoryObjectSendStream[SessionMessage | Exception],
) -> None:
    async with receiver:
        try:
            async for message in receiver:
                await core.write_message(_encode(message))
        except TransportClosedError:
            # Like the SDK stdio client: end the session's read side so a request
            # does not wait forever on a server that can no longer hear it.
            await sender.aclose()


@asynccontextmanager
async def _client_streams(core: Transport) -> AsyncIterator[TransportStreams]:
    read_sender, read_stream = anyio.create_memory_object_stream[SessionMessage | Exception](0)
    write_stream, write_receiver = anyio.create_memory_object_stream[SessionMessage](0)
    async with anyio.create_task_group() as group:
        group.start_soon(_client_reads, core, read_sender)
        group.start_soon(_client_writes, core, write_receiver, read_sender)
        try:
            yield read_stream, write_stream
        finally:
            write_stream.close()
            read_stream.close()
            await core.aclose()
            group.cancel_scope.cancel()


class ClientTransport(AbstractAsyncContextManager[TransportStreams]):
    """An SDK client transport over a core Transport: ``Client(ClientTransport(t), mode=...)``.

    Leaving the context closes the core transport, which the peer sees as end of
    stream, as a stdio server sees its stdin close.
    """

    def __init__(self, core: Transport) -> None:
        self._core = core
        self._stack = AsyncExitStack()

    async def __aenter__(self) -> TransportStreams:
        return await self._stack.enter_async_context(_client_streams(self._core))

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool | None:
        return await self._stack.__aexit__(exc_type, exc, traceback)


async def _server_reads(
    core: Transport,
    sender: ContextSendStream[SessionMessage | Exception],
    replies: ContextSendStream[SessionMessage],
) -> None:
    """The stdin_reader loop of mcp.server.stdio.stdio_server over a core transport."""
    async with sender:
        while (body := await core.read_message()) is not None:
            line = body.decode(_ENCODING, errors=_READ_ERRORS)
            try:
                message = mcp_types.jsonrpc_message_adapter.validate_json(line, by_name=False)
                check_request_id(message, line)
            except ValidationError as exc:
                reply = error_reply(line, exc)
                if reply is not None:
                    # Keep reading, as the SDK does, even if the write side has closed.
                    with contextlib.suppress(*_STREAM_GONE):
                        await replies.send(SessionMessage(reply))
                await sender.send(exc)
                continue
            await sender.send(SessionMessage(message))


async def _server_writes(core: Transport, receiver: ContextReceiveStream[SessionMessage]) -> None:
    """The stdout_writer loop of mcp.server.stdio.stdio_server over a core transport."""
    async with receiver:
        async for message in receiver:
            await core.write_message(_encode(message))


async def serve(server: MCPServer | Server[Any], core: Transport) -> None:
    """Serve ``server`` over ``core`` until the client side ends, then close ``core``.

    Accepts an MCPServer or a lowlevel Server; both eras are served, as by
    ``MCPServer.run()`` over stdio.
    """
    # Any: the lifespan state type of a caller's Server is not known here.
    lowlevel: Server[Any] = server._lowlevel_server if isinstance(server, MCPServer) else server
    read_sender, read_stream = create_context_streams[SessionMessage | Exception](0)
    write_stream, write_receiver = create_context_streams[SessionMessage](0)
    try:
        async with anyio.create_task_group() as group:
            group.start_soon(_server_reads, core, read_sender, write_stream)
            group.start_soon(_server_writes, core, write_receiver)
            await lowlevel.run(read_stream, write_stream, lowlevel.create_initialization_options())
    finally:
        await core.aclose()
