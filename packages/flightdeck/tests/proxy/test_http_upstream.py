"""HttpUpstream against scripted HTTP answers (httpx.MockTransport): formats, sessions, errors."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

import httpx
import pytest

from flightdeck.contracts.errors import ConfigError, ToolServerError
from flightdeck.proxy.http_upstream import HttpUpstream, check_upstream_url, upstream_client
from flightdeck_core.framing import make_frame
from flightdeck_core.streamable_http import CallScope, HttpCall, McpSession, NotInCallError, Relayed
from flightdeck_core.types import Channel, Context, Direction, Era, Frame, FrameKind

URL = "http://127.0.0.1:9/mcp"
CALL = b'{"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"add"}}'
INIT = b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25"}}'
NOTE = b'{"jsonrpc":"2.0","method":"notifications/initialized"}'
RESULT = b'{"jsonrpc":"2.0","id":5,"result":{"content":[]}}'
PROGRESS = b'{"jsonrpc":"2.0","method":"notifications/progress","params":{"progress":1}}'
CTX = Context(
    channel=Channel.TOOL, era=Era.MCP_2026_07_28, run_id="r", task_id="t", trial_index=0, step_index=0,
    virtual_time_ms=0,
)  # fmt: skip


def request(body: bytes) -> Frame:
    return make_frame(Channel.TOOL, Direction.TO_UPSTREAM, body)


@dataclass
class Stream:
    messages: list[bytes] = field(default_factory=list)

    async def server_message(self, body: bytes) -> None:
        self.messages.append(body)


@dataclass
class Server:
    """Answers every request with ``reply`` and keeps what it was sent."""

    reply: Callable[[httpx.Request], httpx.Response]
    seen: list[httpx.Request] = field(default_factory=list)

    def __call__(self, http_request: httpx.Request) -> httpx.Response:
        self.seen.append(http_request)
        return self.reply(http_request)


@dataclass
class Rig:
    server: Server
    upstream: HttpUpstream
    calls: CallScope
    stream: Stream

    async def forward(self, frame: Frame, session: McpSession | None = None) -> tuple[Frame | None, HttpCall]:
        call = HttpCall((("mcp-protocol-version", "2026-07-28"),), session, self.stream)
        with self.calls.entered(call):
            return await self.upstream.forward(CTX, frame), call


@pytest.fixture
async def make() -> AsyncIterator[Callable[[Callable[[httpx.Request], httpx.Response]], Rig]]:
    rigs: list[Rig] = []

    def build(reply: Callable[[httpx.Request], httpx.Response]) -> Rig:
        server, calls = Server(reply), CallScope()
        client = upstream_client(httpx.MockTransport(server))
        rig = Rig(server, HttpUpstream(URL, calls, client, max_message_bytes=1024), calls, Stream())
        rigs.append(rig)
        return rig

    yield build
    for rig in rigs:
        await rig.upstream.aclose()


def events(*bodies: bytes, extra: bytes = b"") -> bytes:
    return extra + b"".join(b"event: message\ndata: " + body + b"\n\n" for body in bodies)


async def test_a_json_answer_becomes_the_response_frame(make: Callable[..., Rig]) -> None:
    rig = make(lambda _: httpx.Response(200, content=RESULT, headers={"content-type": "application/json"}))
    frame, _ = await rig.forward(request(CALL))
    assert frame is not None
    assert (frame.kind, frame.body, frame.status) == (FrameKind.RESPONSE, RESULT, 200)
    assert frame.headers == (("content-type", "application/json"),)
    [sent] = rig.server.seen
    assert sent.content == CALL
    assert sent.headers["accept"] == "application/json, text/event-stream"
    assert sent.headers["mcp-protocol-version"] == "2026-07-28"


async def test_an_event_stream_delivers_server_messages_then_ends_with_the_response(
    make: Callable[..., Rig],
) -> None:
    other = b'{"jsonrpc":"2.0","id":99,"result":{}}'
    body = events(PROGRESS, other, RESULT, extra=b": ping\n\nid: 1\ndata:\n\nevent: custom\ndata: x\n\n")
    rig = make(lambda _: httpx.Response(200, content=body, headers={"content-type": "text/event-stream"}))
    frame, _ = await rig.forward(request(CALL))
    assert frame is not None
    assert (frame.body, frame.status, frame.headers) == (
        RESULT,
        200,
        (("content-type", "text/event-stream"),),
    )
    assert rig.stream.messages == [PROGRESS, other]


async def test_a_final_event_without_its_blank_line_is_not_a_response(make: Callable[..., Rig]) -> None:
    body = b"data: " + RESULT + b"\r"
    rig = make(lambda _: httpx.Response(200, content=body, headers={"content-type": "text/event-stream"}))
    with pytest.raises(ToolServerError, match="ended before the response"):
        await rig.forward(request(CALL))


async def test_the_upstreams_session_is_learned_on_initialize_and_sent_afterwards(
    make: Callable[..., Rig],
) -> None:
    def reply(http_request: httpx.Request) -> httpx.Response:
        headers = {"content-type": "application/json", "mcp-session-id": "upstream-1"}
        return httpx.Response(200, content=RESULT, headers=headers)

    rig = make(reply)
    session = McpSession("proxy-1")
    frame, _ = await rig.forward(request(INIT), session)
    assert session.upstream_id == "upstream-1"
    assert frame is not None
    assert frame.headers == (("content-type", "application/json"),)
    await rig.forward(request(CALL), session)
    assert rig.server.seen[1].headers["mcp-session-id"] == "upstream-1"
    assert "mcp-session-id" not in rig.server.seen[0].headers

    await rig.upstream.end_session(session, (("mcp-protocol-version", "2025-11-25"),))
    deleted = rig.server.seen[-1]
    assert (deleted.method, deleted.headers["mcp-session-id"]) == ("DELETE", "upstream-1")
    await rig.upstream.end_session(McpSession("never-forwarded"), ())
    assert len(rig.server.seen) == 3


async def test_notifications_are_accepted_or_their_answer_is_relayed(make: Callable[..., Rig]) -> None:
    answers = iter(
        [httpx.Response(202), httpx.Response(400, content=b"bad", headers={"content-type": "text/plain"})]
    )
    rig = make(lambda _: next(answers))
    accepted, call = await rig.forward(request(NOTE))
    assert (accepted, call.relayed) == (None, None)
    unknown = request(b"[1,2]")
    assert unknown.kind is FrameKind.UNKNOWN
    refused, call = await rig.forward(unknown)
    assert (refused, call.relayed) == (None, Relayed(400, "text/plain", b"bad"))


@pytest.mark.parametrize("status", [500, 503, 429])
async def test_server_errors_and_rate_limits_are_infrastructure(
    make: Callable[..., Rig], status: int
) -> None:
    rig = make(lambda _: httpx.Response(status, content=b"{}"))
    with pytest.raises(ToolServerError, match=f"HTTP {status}"):
        await rig.forward(request(CALL))


async def test_client_errors_are_answers_the_agent_sees(make: Callable[..., Rig]) -> None:
    error = b'{"jsonrpc":"2.0","id":5,"error":{"code":-32022,"message":"Unsupported protocol version"}}'
    rig = make(lambda _: httpx.Response(400, content=error, headers={"content-type": "application/json"}))
    frame, _ = await rig.forward(request(CALL))
    assert frame is not None
    assert (frame.kind, frame.status, frame.body) == (FrameKind.RESPONSE, 400, error)


async def test_answers_over_the_limit_are_refused(make: Callable[..., Rig]) -> None:
    rig = make(
        lambda _: httpx.Response(200, content=b"x" * 2000, headers={"content-type": "application/json"})
    )
    with pytest.raises(ToolServerError, match="over 1024 bytes"):
        await rig.forward(request(CALL))


async def test_an_unreachable_server_is_a_tool_server_error(make: Callable[..., Rig]) -> None:
    def refuse(http_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=http_request)

    rig = make(refuse)
    with pytest.raises(ToolServerError, match="ConnectError"):
        await rig.forward(request(CALL))
    session = McpSession("s")
    session.upstream_id = "u"
    with pytest.raises(ToolServerError, match="ending the session"):
        await rig.upstream.end_session(session, ())


async def test_forwarding_outside_a_call_is_a_wiring_error(make: Callable[..., Rig]) -> None:
    rig = make(lambda _: httpx.Response(200))
    with pytest.raises(NotInCallError):
        await rig.upstream.forward(CTX, request(CALL))
    assert rig.server.seen == []


@pytest.mark.parametrize("url", ["ftp://127.0.0.1/mcp", "http:///mcp", "/mcp"])
def test_the_upstream_must_be_an_http_url(url: str) -> None:
    with pytest.raises(ConfigError, match="http:// or https://"):
        check_upstream_url(url)
    assert check_upstream_url("https://tools.example/mcp") == "https://tools.example/mcp"
