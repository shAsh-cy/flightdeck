"""The Streamable HTTP listener with a scripted exchanger, in process through httpx.ASGITransport."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from types import SimpleNamespace

import httpx
import msgspec
import pytest

from flightdeck_core.framing import make_frame
from flightdeck_core.http_listener import StreamableHttpListener, rpc_error
from flightdeck_core.sse import SseDecoder
from flightdeck_core.streamable_http import CallScope, HttpCall, McpSession, Relayed
from flightdeck_core.types import Channel, ContextFactory, Direction, Frame, FrameKind, Header

INIT = b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25"}}'
LIST = b'{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
NOTE = b'{"jsonrpc":"2.0","method":"notifications/initialized"}'
RESULT = b'{"jsonrpc":"2.0","id":2,"result":{"tools":[]}}'
JSON_HEADERS = {"content-type": "application/json", "accept": "application/json, text/event-stream"}
STATELESS = {**JSON_HEADERS, "mcp-protocol-version": "2026-07-28", "mcp-method": "tools/list"}

type Answer = Callable[[Frame, HttpCall], Awaitable[Frame | None]]


def response(body: bytes, status: int | None = None, headers: tuple[Header, ...] = ()) -> Frame:
    frame = make_frame(Channel.TOOL, Direction.TO_CLIENT, body)
    return msgspec.structs.replace(frame, status=status, headers=headers)


async def answer_result(frame: Frame, call: HttpCall) -> Frame | None:
    return response(RESULT) if frame.kind is FrameKind.REQUEST else None


@dataclass
class Script:
    """An Exchanger whose answer is scripted; it sees the call the listener entered."""

    calls: CallScope
    answer: Answer = answer_result
    received: list[tuple[Frame, HttpCall]] = field(default_factory=list)

    async def exchange(self, request: Frame, context_for: ContextFactory) -> Frame | None:
        call = self.calls.current()
        self.received.append((request, call))
        return await self.answer(request, call)


@dataclass
class Closer:
    error: Exception | None = None
    ended: list[tuple[McpSession, tuple[Header, ...]]] = field(default_factory=list)

    async def end_session(self, session: McpSession, headers: tuple[Header, ...]) -> None:
        self.ended.append((session, headers))
        if self.error is not None:
            raise self.error


async def no_context(frame: Frame) -> object:
    raise AssertionError("the scripted exchanger builds no context")


@pytest.fixture
async def rig() -> AsyncIterator[SimpleNamespace]:
    calls = CallScope()
    script, closer = Script(calls), Closer()
    ids = iter(f"session-{n}" for n in range(100))
    listener = StreamableHttpListener(
        script,
        no_context,
        calls,
        closer,
        max_body_bytes=4096,
        max_sessions=3,
        new_session_id=lambda: next(ids),
    )  # type: ignore[arg-type]
    transport = httpx.ASGITransport(app=listener)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as http:
        yield SimpleNamespace(http=http, script=script, closer=closer, listener=listener)


def events(body: bytes) -> list[bytes]:
    decoder = SseDecoder(1 << 20)
    return [event.data for event in decoder.feed(body)]


async def initialize(rig: SimpleNamespace) -> str:
    reply = await rig.http.post("/mcp", content=INIT, headers=JSON_HEADERS)
    assert reply.status_code == 200
    return str(reply.headers["mcp-session-id"])


async def test_initialize_opens_a_session_that_later_requests_must_name(rig: SimpleNamespace) -> None:
    session = await initialize(rig)
    assert session == "session-0"
    with_session = {**JSON_HEADERS, "mcp-session-id": session}
    reply = await rig.http.post("/mcp", content=LIST, headers=with_session)
    assert (reply.status_code, reply.content) == (200, RESULT)
    assert reply.headers["content-type"] == "application/json"
    assert reply.headers["mcp-session-id"] == session
    frame, call = rig.script.received[-1]
    assert call.session is not None
    assert call.session.id == session
    assert frame.body == LIST
    assert ("mcp-session-id", session) not in frame.headers

    missing = await rig.http.post("/mcp", content=LIST, headers=JSON_HEADERS)
    assert (missing.status_code, missing.json()["error"]["code"]) == (400, -32600)
    assert missing.json()["id"] == 2
    unknown = await rig.http.post("/mcp", content=LIST, headers={**JSON_HEADERS, "mcp-session-id": "nope"})
    assert unknown.status_code == 404
    again = await rig.http.post("/mcp", content=INIT, headers=with_session)
    assert again.status_code == 400
    assert len(rig.script.received) == 2


async def test_sessions_are_bounded(rig: SimpleNamespace) -> None:
    for _ in range(3):
        await initialize(rig)
    reply = await rig.http.post("/mcp", content=INIT, headers=JSON_HEADERS)
    assert (reply.status_code, reply.json()["error"]["code"]) == (503, -32603)


async def test_stateless_requests_need_no_session_and_get_none(rig: SimpleNamespace) -> None:
    reply = await rig.http.post("/mcp", content=LIST, headers=STATELESS)
    assert (reply.status_code, reply.content) == (200, RESULT)
    assert "mcp-session-id" not in reply.headers
    frame, call = rig.script.received[0]
    assert call.session is None
    assert ("mcp-method", "tools/list") in frame.headers
    assert call.forward_headers == (("mcp-protocol-version", "2026-07-28"), ("mcp-method", "tools/list"))


async def test_notifications_and_unknown_messages_are_accepted_unchanged(rig: SimpleNamespace) -> None:
    session = await initialize(rig)
    headers = {**JSON_HEADERS, "mcp-session-id": session}
    note = await rig.http.post("/mcp", content=NOTE, headers=headers)
    assert (note.status_code, note.content) == (202, b"")
    assert note.headers["mcp-session-id"] == session
    batch = b'[{"jsonrpc":"2.0","id":9,"method":"ping"}]'
    assert (await rig.http.post("/mcp", content=batch, headers=STATELESS)).status_code == 202
    kinds = [(frame.kind, frame.body) for frame, _ in rig.script.received[1:]]
    assert kinds == [(FrameKind.NOTIFICATION, NOTE), (FrameKind.UNKNOWN, batch)]


async def test_the_upstreams_own_answer_to_a_non_request_is_relayed(rig: SimpleNamespace) -> None:
    async def relay(frame: Frame, call: HttpCall) -> Frame | None:
        call.relay(Relayed(400, "application/json", b'{"error":"bad"}'))
        return None

    rig.script.answer = relay
    reply = await rig.http.post("/mcp", content=b"{not json", headers=STATELESS)
    assert (reply.status_code, reply.content) == (400, b'{"error":"bad"}')


async def test_server_messages_before_the_response_turn_it_into_an_event_stream(rig: SimpleNamespace) -> None:
    progress = b'{"jsonrpc":"2.0","method":"notifications/progress","params":{"progress":1}}'

    async def stream(frame: Frame, call: HttpCall) -> Frame | None:
        await call.stream.server_message(progress)
        return response(RESULT, 200, (("content-type", "application/json"),))

    rig.script.answer = stream
    reply = await rig.http.post("/mcp", content=LIST, headers=STATELESS)
    assert reply.status_code == 200
    assert reply.headers["content-type"] == "text/event-stream"
    assert reply.headers["cache-control"] == "no-cache"
    assert events(reply.content) == [progress, RESULT]


async def test_the_response_keeps_the_format_and_status_it_was_recorded_with(rig: SimpleNamespace) -> None:
    answers = iter(
        [
            response(RESULT, 200, (("content-type", "text/event-stream"),)),
            response(
                b'{"jsonrpc":"2.0","id":2,"error":{"code":-32022}}',
                400,
                (("content-type", "application/json"),),
            ),
            response(RESULT),
        ]
    )

    async def recorded(frame: Frame, call: HttpCall) -> Frame | None:
        return next(answers)

    rig.script.answer = recorded
    as_events = await rig.http.post("/mcp", content=LIST, headers=STATELESS)
    assert (as_events.headers["content-type"], events(as_events.content)) == ("text/event-stream", [RESULT])
    refused = await rig.http.post("/mcp", content=LIST, headers=STATELESS)
    assert (refused.status_code, refused.json()["error"]["code"]) == (400, -32022)
    rendered = await rig.http.post("/mcp", content=LIST, headers=STATELESS)
    assert (rendered.status_code, rendered.headers["content-type"]) == (200, "application/json")


async def test_a_failed_exchange_is_answered_with_an_error(rig: SimpleNamespace) -> None:
    async def fail(frame: Frame, call: HttpCall) -> Frame | None:
        raise RuntimeError("tool server gone")

    rig.script.answer = fail
    reply = await rig.http.post("/mcp", content=LIST, headers=STATELESS)
    assert reply.status_code == 502
    assert reply.json() == {
        "jsonrpc": "2.0",
        "id": 2,
        "error": {"code": -32603, "message": "the proxy could not complete the exchange: RuntimeError"},
    }
    note = await rig.http.post("/mcp", content=NOTE, headers=STATELESS)
    assert (note.status_code, note.json()["id"]) == (502, None)


async def test_a_failure_after_the_stream_started_ends_it_with_an_error_event(rig: SimpleNamespace) -> None:
    async def fail_late(frame: Frame, call: HttpCall) -> Frame | None:
        await call.stream.server_message(NOTE)
        raise RuntimeError("cut")

    rig.script.answer = fail_late
    reply = await rig.http.post("/mcp", content=LIST, headers=STATELESS)
    note, error = events(reply.content)
    assert note == NOTE
    assert msgspec.json.decode(error)["error"]["code"] == -32603


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"content-type": "text/plain", "accept": "application/json, text/event-stream"}, 415),
        ({"content-type": "application/json", "accept": "application/json"}, 406),
        ({"content-type": "application/json", "accept": "text/html"}, 406),
    ],
)
async def test_posts_the_spec_does_not_allow_are_refused(
    rig: SimpleNamespace, headers: dict[str, str], status: int
) -> None:
    reply = await rig.http.post("/mcp", content=LIST, headers=headers)
    assert (reply.status_code, reply.json()["id"]) == (status, None)
    assert rig.script.received == []


async def test_bodies_over_the_limit_are_refused(rig: SimpleNamespace) -> None:
    reply = await rig.http.post("/mcp", content=b" " * 5000, headers=STATELESS)
    assert reply.status_code == 413
    assert rig.script.received == []


async def test_get_streams_other_methods_and_other_paths_are_refused(rig: SimpleNamespace) -> None:
    get = await rig.http.get("/mcp", headers={"accept": "text/event-stream"})
    assert (get.status_code, get.headers["allow"]) == (405, "POST, DELETE")
    assert "no GET event stream" in get.json()["error"]["message"]
    assert (await rig.http.put("/mcp", content=b"")).status_code == 405
    elsewhere = await rig.http.post("/other", content=LIST, headers=STATELESS)
    assert (elsewhere.status_code, elsewhere.json()["error"]["message"]) == (404, "the MCP endpoint is /mcp")


async def test_delete_ends_the_session_here_and_upstream(rig: SimpleNamespace) -> None:
    assert (await rig.http.delete("/mcp")).status_code == 400
    assert (await rig.http.delete("/mcp", headers={"mcp-session-id": "nope"})).status_code == 404
    session = await initialize(rig)
    headers = {"mcp-session-id": session, "mcp-protocol-version": "2025-11-25"}
    assert (await rig.http.delete("/mcp", headers=headers)).status_code == 200
    [(ended, forwarded)] = rig.closer.ended
    assert (ended.id, forwarded) == (session, (("mcp-protocol-version", "2025-11-25"),))
    reply = await rig.http.post("/mcp", content=LIST, headers={**JSON_HEADERS, "mcp-session-id": session})
    assert reply.status_code == 404


async def test_a_failure_to_end_the_upstream_session_still_ends_this_one(rig: SimpleNamespace) -> None:
    rig.closer.error = RuntimeError("upstream gone")
    session = await initialize(rig)
    assert (await rig.http.delete("/mcp", headers={"mcp-session-id": session})).status_code == 200


async def test_a_client_that_leaves_mid_body_is_not_answered(rig: SimpleNamespace) -> None:
    sent: list[object] = []
    messages = iter([{"type": "http.request", "body": b"{", "more_body": True}, {"type": "http.disconnect"}])

    async def receive() -> dict[str, object]:
        return next(messages)

    async def send(message: dict[str, object]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/mcp",
        "headers": [(name.encode(), value.encode()) for name, value in STATELESS.items()],
    }
    await rig.listener(scope, receive, send)
    await rig.listener({"type": "lifespan"}, receive, send)
    assert sent == []
    assert rig.script.received == []


async def test_a_client_gone_before_the_answer_is_not_an_error(rig: SimpleNamespace) -> None:
    messages = iter([{"type": "http.request", "body": LIST}])

    async def receive() -> dict[str, object]:
        return next(messages)

    async def send(message: dict[str, object]) -> None:
        raise ConnectionResetError("client went away")

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/mcp",
        "headers": [(name.encode(), value.encode()) for name, value in STATELESS.items()],
    }
    await rig.listener(scope, receive, send)
    assert len(rig.script.received) == 1


def test_rpc_errors_are_compact_json() -> None:
    assert (
        rpc_error(None, -32600, "no") == b'{"jsonrpc":"2.0","id":null,"error":{"code":-32600,"message":"no"}}'
    )
