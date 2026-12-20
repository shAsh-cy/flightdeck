"""Header rules, sessions, the call scope and the local-callers guard."""

from __future__ import annotations

import httpx
import pytest

from flightdeck_core.local_callers import (
    LOOPBACK_HOSTS,
    LocalCallersOnly,
    Receive,
    Scope,
    Send,
    host_name,
    is_local_caller,
)
from flightdeck_core.streamable_http import (
    CallScope,
    HttpCall,
    NotInCallError,
    Relayed,
    SessionTable,
    accepts,
    forwarded_headers,
    header_value,
    is_stateless,
    media_type,
    recorded_headers,
)


class Sink:
    async def server_message(self, body: bytes) -> None:
        raise AssertionError("not used")


def test_media_types_and_accept_ranges() -> None:
    assert media_type("Text/Event-Stream; charset=utf-8") == "text/event-stream"
    assert media_type(None) == ""
    assert accepts("application/json, text/event-stream", "text/event-stream")
    assert accepts("application/*;q=0.5", "application/json")
    assert accepts("*/*", "text/event-stream")
    assert not accepts("application/json", "text/event-stream")
    assert not accepts(None, "application/json")


def test_forwarded_headers_are_the_mcp_routing_headers_in_order() -> None:
    headers = [
        ("content-type", "application/json"),
        ("mcp-protocol-version", "2026-07-28"),
        ("authorization", "Bearer secret"),
        ("mcp-method", "tools/call"),
        ("mcp-session-id", "abc"),
        ("mcp-name", "add"),
        ("mcp-param-region", "eu"),
        ("cookie", "c=1"),
    ]
    assert forwarded_headers(headers) == (
        ("mcp-protocol-version", "2026-07-28"),
        ("mcp-method", "tools/call"),
        ("mcp-name", "add"),
        ("mcp-param-region", "eu"),
    )
    assert recorded_headers(headers) == (
        ("content-type", "application/json"),
        ("mcp-protocol-version", "2026-07-28"),
        ("mcp-method", "tools/call"),
        ("mcp-name", "add"),
    )
    assert header_value(headers, "mcp-name") == "add"
    assert header_value(headers, "absent") is None


@pytest.mark.parametrize(
    ("version", "stateless"),
    [(None, False), ("2025-11-25", False), ("2024-11-05", False), ("2026-07-28", True), ("2099-01-01", True)],
)
def test_the_era_of_a_request_follows_its_protocol_version_header(
    version: str | None, stateless: bool
) -> None:
    headers = [] if version is None else [("mcp-protocol-version", version)]
    assert is_stateless(headers) is stateless


def test_the_session_table_is_bounded() -> None:
    table = SessionTable(2)
    first, second = table.open("a"), table.open("b")
    assert first is not None
    assert second is not None
    assert table.open("c") is None
    assert table.get("a") is first
    assert first.upstream_id is None
    assert table.close("a") is first
    assert table.close("a") is None
    assert table.open("c") is not None


def test_the_call_scope_holds_the_current_call_and_restores_the_previous_one() -> None:
    scope = CallScope()
    with pytest.raises(NotInCallError):
        scope.current()
    outer, inner = HttpCall((), None, Sink()), HttpCall((), None, Sink())
    with scope.entered(outer):
        with scope.entered(inner):
            assert scope.current() is inner
        assert scope.current() is outer
        outer.relay(Relayed(400, "application/json", b"{}"))
    assert outer.relayed == Relayed(400, "application/json", b"{}")
    with pytest.raises(NotInCallError):
        scope.current()


def test_host_names_lose_their_port() -> None:
    assert host_name("127.0.0.1:8765") == "127.0.0.1"
    assert host_name("[::1]:80") == "[::1]"
    assert host_name("localhost") == "localhost"
    assert is_local_caller([("host", "localhost:1"), ("host", "evil.example")], LOOPBACK_HOSTS)
    assert not is_local_caller([("host", "evil.example")], LOOPBACK_HOSTS)
    assert not is_local_caller([("host", "127.0.0.1"), ("origin", "null")], LOOPBACK_HOSTS)
    assert not is_local_caller([], LOOPBACK_HOSTS)


async def _ok(scope: Scope, receive: Receive, send: Send) -> None:
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


async def _refused(scope: Scope, receive: Receive, send: Send) -> None:
    await send({"type": "http.response.start", "status": 403, "headers": []})
    await send({"type": "http.response.body", "body": b"no"})


async def test_the_guard_refuses_what_a_web_page_could_send() -> None:
    app = LocalCallersOnly(_ok, allowed_hosts=LOOPBACK_HOSTS, refusal=_refused)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as http:
        assert (await http.get("/")).text == "ok"
        assert (await http.get("/", headers={"host": "attacker.example"})).status_code == 403
        assert (await http.post("/", headers={"origin": "https://attacker.example"})).status_code == 403


async def test_the_guard_lets_lifespan_scopes_through() -> None:
    seen: list[str] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        seen.append(scope["type"])

    guard = LocalCallersOnly(app, allowed_hosts=LOOPBACK_HOSTS, refusal=_refused)
    await guard({"type": "lifespan"}, _never, _discard)
    assert seen == ["lifespan"]


async def _never() -> dict[str, object]:
    raise AssertionError("not received")


async def _discard(message: dict[str, object]) -> None:
    raise AssertionError("not sent")
