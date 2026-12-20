"""The client-facing side of an MCP Streamable HTTP proxy, as a plain ASGI app.

One endpoint (``/mcp`` by default). A POST carries one JSON-RPC message; its
body becomes one frame, byte for byte, and runs through the Exchanger. The
answer to a request is its response frame, sent as ``application/json`` or,
when the frame says it arrived as an event or a server message came first, as
a ``text/event-stream`` of events. Anything else is answered ``202 Accepted``,
or with the upstream's own answer when it had one (``HttpCall.relayed``).

Stateful-era sessions are the proxy's own: it issues ``Mcp-Session-Id`` on
``initialize`` and checks it afterwards, the same in record and in replay, so
the client never sees the upstream's id and replay needs no upstream. DELETE
ends a session. There is no GET event stream: GET is answered 405.
"""

from __future__ import annotations

import contextlib
import logging
import secrets
from collections.abc import Callable
from typing import Final

import msgspec

from flightdeck_core.errors import MessageTooLargeError
from flightdeck_core.framing import FrameInfo, classify, request_id_of
from flightdeck_core.local_callers import Receive, Scope, Send, header_pairs
from flightdeck_core.sse import encode_event
from flightdeck_core.streamable_http import (
    EVENT_STREAM,
    JSON,
    SESSION_HEADER,
    CallScope,
    HttpCall,
    McpSession,
    SessionCloser,
    SessionTable,
    accepts,
    forwarded_headers,
    header_value,
    is_stateless,
    media_type,
    recorded_headers,
)
from flightdeck_core.transports import MAX_MESSAGE_BYTES
from flightdeck_core.types import Channel, ContextFactory, Direction, Exchanger, Frame, FrameKind

__all__ = ["MAX_SESSIONS", "MCP_PATH", "StreamableHttpListener", "rpc_error"]

MCP_PATH: Final = "/mcp"
MAX_SESSIONS: Final = 64
INVALID_REQUEST: Final = -32600
INTERNAL_ERROR: Final = -32603
_ALLOW: Final = (b"allow", b"POST, DELETE")
_NO_CACHE: Final = (b"cache-control", b"no-cache")
_ENCODER: Final = msgspec.json.Encoder()

_log = logging.getLogger(__name__)

type RawHeader = tuple[bytes, bytes]


def rpc_error(message_id: object, code: int, message: str) -> bytes:
    """A compact JSON-RPC error object; ``message_id`` None for HTTP-level refusals."""
    return _ENCODER.encode({"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": message}})


def _random_session_id() -> str:
    # An access credential for the session, not a choice that affects behaviour:
    # it is never recorded, so it needs no seed (see docs/ADR/0016).
    return secrets.token_hex(16)


class _Refusal(msgspec.Struct, frozen=True):
    status: int
    message: str
    code: int = INVALID_REQUEST


class _Writer:
    """One HTTP response: either a whole body, or an event stream once one has started.
    Implements ServerMessageSink for the call."""

    __slots__ = ("_send", "_session_id", "_streaming")

    def __init__(self, send: Send, session: McpSession | None) -> None:
        self._send = send
        self._session_id = session.id if session is not None else None
        self._streaming = False

    async def _start(self, status: int, content_type: str | None, extra: tuple[RawHeader, ...] = ()) -> None:
        headers = list(extra)
        if content_type is not None:
            headers.append((b"content-type", content_type.encode("latin-1")))
        if self._session_id is not None:
            headers.append((SESSION_HEADER.encode(), self._session_id.encode()))
        await self._emit({"type": "http.response.start", "status": status, "headers": headers})

    async def _emit(self, message: dict[str, object]) -> None:
        # A client that went away cannot be answered; the exchange has completed anyway.
        with contextlib.suppress(OSError):
            await self._send(message)

    async def _event(self, body: bytes, *, last: bool) -> None:
        if not self._streaming:
            self._streaming = True
            await self._start(200, EVENT_STREAM, (_NO_CACHE,))
        await self._emit({"type": "http.response.body", "body": encode_event(body), "more_body": not last})

    async def server_message(self, body: bytes) -> None:
        await self._event(body, last=False)

    async def whole(
        self, status: int, content_type: str | None, body: bytes, extra: tuple[RawHeader, ...] = ()
    ) -> None:
        await self._start(status, content_type, extra)
        await self._emit({"type": "http.response.body", "body": body})

    async def response(self, frame: Frame) -> None:
        content_type = header_value(frame.headers, "content-type")
        if self._streaming or media_type(content_type) == EVENT_STREAM:
            await self._event(frame.body, last=True)
        else:
            await self.whole(frame.status or 200, content_type or JSON, frame.body)

    async def error(self, status: int, message_id: object, refusal: _Refusal) -> None:
        body = rpc_error(message_id, refusal.code, refusal.message)
        if self._streaming:
            await self._event(body, last=True)
        else:
            await self.whole(status, JSON, body)


async def _read_body(receive: Receive, limit: int) -> bytes | None:
    """The whole request body, or None if the client disconnected first."""
    body = bytearray()
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return None
        body += message.get("body", b"")
        if len(body) > limit:
            raise MessageTooLargeError(f"request body over {limit} bytes")
        if not message.get("more_body", False):
            return bytes(body)


def _content_refusal(headers: list[tuple[str, str]]) -> _Refusal | None:
    if media_type(header_value(headers, "content-type")) != JSON:
        return _Refusal(415, "Content-Type must be application/json")
    accept = header_value(headers, "accept")
    if not (accepts(accept, JSON) and accepts(accept, EVENT_STREAM)):
        return _Refusal(406, "Accept must include application/json and text/event-stream")
    return None


def _is_initialize(info: FrameInfo) -> bool:
    return info.kind is FrameKind.REQUEST and info.method == "initialize"


class StreamableHttpListener:
    """ASGI app serving one MCP endpoint through ``exchanger``.

    ``calls`` must be the CallScope the upstream reads; ``closer`` ends upstream
    sessions when the client deletes its own. Wrap it in LocalCallersOnly and
    serve it on loopback only.
    """

    __slots__ = ("_calls", "_closer", "_context_for", "_exchanger", "_limit", "_new_id", "_path", "_sessions")

    def __init__(  # noqa: PLR0913 - collaborators and limits, each injected once
        self,
        exchanger: Exchanger,
        context_for: ContextFactory,
        calls: CallScope,
        closer: SessionCloser,
        *,
        path: str = MCP_PATH,
        max_body_bytes: int = MAX_MESSAGE_BYTES,
        max_sessions: int = MAX_SESSIONS,
        new_session_id: Callable[[], str] = _random_session_id,
    ) -> None:
        self._exchanger = exchanger
        self._context_for = context_for
        self._calls = calls
        self._closer = closer
        self._path = path
        self._limit = max_body_bytes
        self._sessions = SessionTable(max_sessions)
        self._new_id = new_session_id

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return
        writer = _Writer(send, None)
        if scope["path"] != self._path:
            await writer.error(404, None, _Refusal(404, f"the MCP endpoint is {self._path}"))
        elif scope["method"] == "POST":
            await self._post(scope, receive, send)
        elif scope["method"] == "DELETE":
            await self._delete(header_pairs(scope), writer)
        else:
            refusal = _Refusal(405, "only POST and DELETE are served; there is no GET event stream")
            body = rpc_error(None, refusal.code, refusal.message)
            await writer.whole(405, JSON, body, (_ALLOW,))

    async def _post(self, scope: Scope, receive: Receive, send: Send) -> None:
        headers = header_pairs(scope)
        refusal = _content_refusal(headers)
        if refusal is not None:
            await _Writer(send, None).error(refusal.status, None, refusal)
            return
        try:
            body = await _read_body(receive, self._limit)
        except MessageTooLargeError:
            await _Writer(send, None).error(
                413, None, _Refusal(413, f"request body over {self._limit} bytes")
            )
            return
        if body is None:
            return
        info = classify(body)
        session, refusal = self._session_for(headers, info)
        writer = _Writer(send, session)
        if refusal is not None:
            await writer.error(refusal.status, request_id_of(body), refusal)
            return
        frame = Frame(
            channel=Channel.TOOL,
            direction=Direction.TO_UPSTREAM,
            kind=info.kind,
            body=body,
            method=info.method,
            headers=recorded_headers(headers),
        )
        await self._exchange(frame, HttpCall(forwarded_headers(headers), session, writer), writer)

    def _session_for(
        self, headers: list[tuple[str, str]], info: FrameInfo
    ) -> tuple[McpSession | None, _Refusal | None]:
        if is_stateless(headers):
            return None, None
        given = header_value(headers, SESSION_HEADER)
        if _is_initialize(info):
            if given is not None:
                return None, _Refusal(400, "initialize must not carry an Mcp-Session-Id header")
            session = self._sessions.open(self._new_id())
            if session is None:
                return None, _Refusal(503, "too many open sessions", INTERNAL_ERROR)
            return session, None
        if given is None:
            return None, _Refusal(400, "Mcp-Session-Id header is required after initialize")
        session = self._sessions.get(given)
        return (session, None) if session is not None else (None, _Refusal(404, "session not found"))

    async def _exchange(self, frame: Frame, call: HttpCall, writer: _Writer) -> None:
        try:
            with self._calls.entered(call):
                response = await self._exchanger.exchange(frame, self._context_for)
        except Exception as exc:  # noqa: BLE001 - the listener is a process boundary: answer, never crash
            # The type only: the message may quote recorded content.
            _log.warning("tool exchange failed: %s", type(exc).__name__)
            message_id = request_id_of(frame.body) if frame.kind is FrameKind.REQUEST else None
            message = f"the proxy could not complete the exchange: {type(exc).__name__}"
            await writer.error(502, message_id, _Refusal(502, message, INTERNAL_ERROR))
            return
        if response is not None:
            await writer.response(response)
        elif call.relayed is not None:
            relayed = call.relayed
            await writer.whole(relayed.status, relayed.content_type, relayed.body)
        else:
            await writer.whole(202, None, b"")

    async def _delete(self, headers: list[tuple[str, str]], writer: _Writer) -> None:
        given = header_value(headers, SESSION_HEADER)
        if given is None:
            await writer.error(400, None, _Refusal(400, "DELETE needs an Mcp-Session-Id header"))
            return
        session = self._sessions.close(given)
        if session is None:
            await writer.error(404, None, _Refusal(404, "session not found"))
            return
        try:
            await self._closer.end_session(session, forwarded_headers(headers))
        except Exception as exc:  # noqa: BLE001 - the client's session is over either way
            _log.warning("ending the upstream session failed: %s", type(exc).__name__)
        await writer.whole(200, None, b"")
