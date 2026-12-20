"""The Upstream at the end of the tool pipeline when the server speaks MCP Streamable HTTP.

Each forwarded frame is POSTed as is. The server may answer a request with
``application/json`` or with a ``text/event-stream``; in the second case the
event whose data is the response to this request ends the exchange, and every
event before it (server notifications and server requests) goes to the client's
stream for this call unchanged and unrecorded, as server messages do on stdio.
The response frame's body is exactly the response body or the event's data,
never re-encoded (I10). The upstream's own session id stays here: the client
sees only the proxy's.
"""

from __future__ import annotations

from typing import Final

import httpx
import msgspec

from flightdeck.contracts.errors import ConfigError, ToolServerError
from flightdeck_core.framing import classify, request_id_of
from flightdeck_core.sse import DEFAULT_EVENT, SseDecoder, SseEvent
from flightdeck_core.streamable_http import (
    EVENT_STREAM,
    JSON,
    SESSION_HEADER,
    CallScope,
    HttpCall,
    McpSession,
    Relayed,
    media_type,
    recorded_headers,
)
from flightdeck_core.transports import MAX_MESSAGE_BYTES
from flightdeck_core.types import Channel, Context, Direction, Frame, FrameKind, Header

__all__ = ["UPSTREAM_TIMEOUT", "HttpUpstream", "check_upstream_url", "upstream_client"]

UPSTREAM_TIMEOUT: Final = httpx.Timeout(30.0, read=None)
"""Connecting is bounded; reading is not, because a tool call may legitimately run long
(the stdio proxy does not bound it either)."""
_ACCEPT: Final = f"{JSON}, {EVENT_STREAM}"
_TOO_MANY_REQUESTS: Final = 429
_SERVER_ERROR: Final = 500
_ACCEPTED: Final = 202
_ID: Final = msgspec.json.Encoder()


def check_upstream_url(url: str) -> str:
    """``url`` if it is an http or https URL with a host; ConfigError otherwise."""
    parsed = httpx.URL(url)
    if parsed.scheme not in {"http", "https"} or not parsed.host:
        raise ConfigError(f"the upstream must be an http:// or https:// URL, not {url!r}")
    return url


def upstream_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """A client that ignores proxy settings in the environment and never follows redirects."""
    return httpx.AsyncClient(transport=transport, trust_env=False, timeout=UPSTREAM_TIMEOUT)


def _infrastructure(response: httpx.Response) -> bool:
    """A real 429 or a server error is infrastructure, never the agent's fault (I5)."""
    return response.status_code >= _SERVER_ERROR or response.status_code == _TOO_MANY_REQUESTS


def _response_frame(body: bytes, response: httpx.Response) -> Frame:
    return Frame(
        channel=Channel.TOOL,
        direction=Direction.TO_CLIENT,
        kind=classify(body).kind,
        body=body,
        status=response.status_code,
        headers=recorded_headers(response.headers.multi_items()),
    )


class HttpUpstream:
    """Implements flightdeck_core.types.Upstream and SessionCloser over httpx.

    Must run inside a call entered on ``calls`` (the listener does that), which
    supplies the headers to forward, the session and the client's stream.
    """

    __slots__ = ("_calls", "_client", "_limit", "_url")

    def __init__(
        self,
        url: str,
        calls: CallScope,
        client: httpx.AsyncClient,
        max_message_bytes: int = MAX_MESSAGE_BYTES,
    ) -> None:
        self._url = check_upstream_url(url)
        self._calls = calls
        self._client = client
        self._limit = max_message_bytes

    async def forward(self, ctx: Context, request: Frame) -> Frame | None:  # noqa: ARG002 - Upstream protocol
        call = self._calls.current()
        try:
            return await self._post(call, request)
        except httpx.HTTPError as exc:
            raise ToolServerError(f"the tool server at {self._url} failed: {type(exc).__name__}") from exc

    async def end_session(self, session: McpSession, headers: tuple[Header, ...]) -> None:
        """DELETE the upstream's session, if this proxy ever learned one (never in replay)."""
        if session.upstream_id is None:
            return
        try:
            await self._client.delete(self._url, headers=[*headers, (SESSION_HEADER, session.upstream_id)])
        except httpx.HTTPError as exc:
            raise ToolServerError(f"ending the session at {self._url} failed: {type(exc).__name__}") from exc

    async def aclose(self) -> None:
        await self._client.aclose()

    def _headers(self, call: HttpCall) -> list[Header]:
        headers = [("accept", _ACCEPT), ("content-type", JSON), *call.forward_headers]
        if call.session is not None and call.session.upstream_id is not None:
            headers.append((SESSION_HEADER, call.session.upstream_id))
        return headers

    async def _post(self, call: HttpCall, request: Frame) -> Frame | None:
        http_request = self._client.build_request(
            "POST", self._url, content=request.body, headers=self._headers(call)
        )
        response = await self._client.send(http_request, stream=True)
        try:
            if _infrastructure(response):
                raise ToolServerError(f"the tool server at {self._url} answered HTTP {response.status_code}")
            if call.session is not None and request.method == "initialize":
                call.session.upstream_id = response.headers.get(SESSION_HEADER, call.session.upstream_id)
            if request.kind is not FrameKind.REQUEST:
                await self._relay(call, response)
                return None
            if media_type(response.headers.get("content-type")) == EVENT_STREAM:
                return await self._from_events(call, request, response)
            return _response_frame(await self._read(response), response)
        finally:
            await response.aclose()

    async def _read(self, response: httpx.Response) -> bytes:
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body += chunk
            if len(body) > self._limit:
                raise ToolServerError(f"the tool server sent an answer over {self._limit} bytes")
        return bytes(body)

    async def _relay(self, call: HttpCall, response: httpx.Response) -> None:
        """A notification, a client response or an unknown message: the server owes no
        JSON-RPC response, but whatever it did answer reaches the client."""
        body = await self._read(response)
        if response.status_code == _ACCEPTED and not body:
            return
        call.relay(Relayed(response.status_code, response.headers.get("content-type"), body))

    async def _from_events(self, call: HttpCall, request: Frame, response: httpx.Response) -> Frame:
        decoder = SseDecoder(self._limit)
        wanted = _ID.encode(request_id_of(request.body))
        async for chunk in response.aiter_bytes():
            for event in decoder.feed(chunk):
                if (frame := await self._event(call, event, wanted, response)) is not None:
                    return frame
        for event in decoder.finish():
            if (frame := await self._event(call, event, wanted, response)) is not None:
                return frame
        raise ToolServerError("the tool server's event stream ended before the response")

    async def _event(
        self, call: HttpCall, event: SseEvent, wanted: bytes, response: httpx.Response
    ) -> Frame | None:
        """The response frame if ``event`` carries it; otherwise pass the message on."""
        if event.event != DEFAULT_EVENT or not event.data:
            return None
        info = classify(event.data)
        if info.kind is FrameKind.RESPONSE and _ID.encode(info.id) == wanted:
            return _response_frame(event.data, response)
        await call.stream.server_message(event.data)
        return None
