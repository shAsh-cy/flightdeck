"""MCP Streamable HTTP for a proxy: header rules, sessions and the per-request call.

The client-facing listener (http_listener.py) and an upstream that POSTs to a
real server share one ``CallScope``. The listener enters an ``HttpCall`` for
each POST before running the exchange; the upstream, deep inside the pipeline,
reads it to learn which headers to forward, which session the request belongs
to and where server messages that arrive before the response must go. Frames
stay exactly the bytes of one JSON-RPC message (invariant I10); everything
HTTP-only travels in the call.
"""

from __future__ import annotations

import contextlib
import contextvars
from collections.abc import Iterable, Iterator
from typing import Final, Protocol

import msgspec

from flightdeck_core.errors import FlightdeckCoreError
from flightdeck_core.framing import HANDSHAKE_VERSIONS, allowed_headers
from flightdeck_core.types import Header

__all__ = [
    "EVENT_STREAM",
    "JSON",
    "PROTOCOL_VERSION_HEADER",
    "SESSION_HEADER",
    "CallScope",
    "HttpCall",
    "McpSession",
    "NotInCallError",
    "Relayed",
    "ServerMessageSink",
    "SessionCloser",
    "SessionTable",
    "accepts",
    "forwarded_headers",
    "header_value",
    "is_stateless",
    "media_type",
    "recorded_headers",
]

JSON: Final = "application/json"
EVENT_STREAM: Final = "text/event-stream"
SESSION_HEADER: Final = "mcp-session-id"
PROTOCOL_VERSION_HEADER: Final = "mcp-protocol-version"
_ROUTING_HEADERS: Final = frozenset({PROTOCOL_VERSION_HEADER, "mcp-method", "mcp-name"})
_PARAM_PREFIX: Final = "mcp-param-"


class NotInCallError(FlightdeckCoreError):
    """An upstream that needs the HTTP call was used outside the listener."""


def header_value(headers: Iterable[tuple[str, str]], name: str) -> str | None:
    """The first value of header ``name`` (lower case), or None."""
    return next((value for key, value in headers if key == name), None)


def media_type(content_type: str | None) -> str:
    """``text/event-stream; charset=utf-8`` -> ``text/event-stream``."""
    return (content_type or "").partition(";")[0].strip().lower()


def accepts(accept: str | None, wanted: str) -> bool:
    """Whether an Accept header admits media type ``wanted`` (wildcards included)."""
    family = wanted.split("/", 1)[0] + "/*"
    ranges = {media_type(part) for part in (accept or "").split(",")}
    return bool(ranges & {wanted, family, "*/*"})


def forwarded_headers(headers: Iterable[tuple[str, str]]) -> tuple[Header, ...]:
    """The client headers an upstream server must see: MCP-Protocol-Version, Mcp-Method,
    Mcp-Name and every Mcp-Param-* header, unchanged and in order. The session id is
    not among them: the proxy and the upstream each have their own."""
    return tuple(
        (name, value) for name, value in headers if name in _ROUTING_HEADERS or name.startswith(_PARAM_PREFIX)
    )


def recorded_headers(headers: Iterable[tuple[str, str]]) -> tuple[Header, ...]:
    """The interceptor allow-list without the session id, which is a fresh random value
    each run and would make a recording differ from its replay."""
    return tuple(pair for pair in allowed_headers(headers) if pair[0] != SESSION_HEADER)


def is_stateless(headers: Iterable[tuple[str, str]]) -> bool:
    """A request of the stateless era: its MCP-Protocol-Version is not a version the
    initialize handshake negotiates. Absent means the stateful era (the spec's default)."""
    version = header_value(headers, PROTOCOL_VERSION_HEADER)
    return version is not None and version not in HANDSHAKE_VERSIONS


class McpSession:
    """One stateful-era session the proxy issued, and the upstream's own id for it."""

    __slots__ = ("id", "upstream_id")

    def __init__(self, session_id: str) -> None:
        self.id = session_id
        self.upstream_id: str | None = None
        """Set by the upstream from its server's answer to initialize; None in replay."""


class SessionTable:
    """The sessions one listener has issued. Bounded so a looping client cannot grow it."""

    __slots__ = ("_limit", "_sessions")

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._sessions: dict[str, McpSession] = {}

    def open(self, session_id: str) -> McpSession | None:
        """A new session, or None when ``limit`` sessions are already open."""
        if len(self._sessions) >= self._limit:
            return None
        session = McpSession(session_id)
        self._sessions[session_id] = session
        return session

    def get(self, session_id: str) -> McpSession | None:
        return self._sessions.get(session_id)

    def close(self, session_id: str) -> McpSession | None:
        return self._sessions.pop(session_id, None)


class Relayed(msgspec.Struct, frozen=True):
    """The upstream's own HTTP answer to a message that has no JSON-RPC response."""

    status: int
    content_type: str | None
    body: bytes


class ServerMessageSink(Protocol):
    async def server_message(self, body: bytes) -> None:
        """Deliver a server message (notification or request) on this call's stream."""
        ...


class HttpCall:
    """What one POST carries beyond its body. Mutated only by the upstream, through
    ``relay`` and the session's ``upstream_id``."""

    __slots__ = ("forward_headers", "relayed", "session", "stream")

    def __init__(
        self, forward_headers: tuple[Header, ...], session: McpSession | None, stream: ServerMessageSink
    ) -> None:
        self.forward_headers = forward_headers
        self.session = session
        self.stream = stream
        self.relayed: Relayed | None = None

    def relay(self, answer: Relayed) -> None:
        """Hand the upstream's answer to a notification or unknown message to the client."""
        self.relayed = answer


class CallScope:
    """The HttpCall of the exchange running in the current task.

    A ContextVar, because the call has to cross the pipeline, whose Upstream
    protocol carries only the frame. One CallScope is shared by a listener and
    its upstream and lives as long as they do.
    """

    __slots__ = ("_current",)

    def __init__(self) -> None:
        self._current: contextvars.ContextVar[HttpCall] = contextvars.ContextVar("flightdeck_http_call")

    @contextlib.contextmanager
    def entered(self, call: HttpCall) -> Iterator[HttpCall]:
        token = self._current.set(call)
        try:
            yield call
        finally:
            self._current.reset(token)

    def current(self) -> HttpCall:
        try:
            return self._current.get()
        except LookupError:
            raise NotInCallError("no HTTP call is in progress in this task") from None


class SessionCloser(Protocol):
    async def end_session(self, session: McpSession, headers: tuple[Header, ...]) -> None:
        """The client ended ``session`` (HTTP DELETE); end the upstream's session too."""
        ...
