"""The gateway ASGI app against a fake registry, in process through httpx.ASGITransport."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import msgspec
import pytest

from flightdeck.contracts.errors import (
    InfrastructureError,
    ProviderError,
    ReplayDivergenceError,
    ToolServerError,
)
from flightdeck.contracts.ports import StepTicket
from flightdeck.gateway import FinalStatusBody, HubInfo, ProviderUpstream, create_gateway_app
from flightdeck.gateway.app import MAX_BODY_BYTES
from flightdeck.providers.http import response_frame
from flightdeck_core.types import Channel, Context, Direction, Era, Frame, FrameKind

CHAT = "/t/tok/v1/chat/completions"
BODY = b'{"model":"simulated-v1","messages":[{"role":"user","content":"hi"}]}'

# Fixtures (session, registry, client, info) come from conftest.py; the fakes are
# plain classes, so they are typed loosely here.
type Fake = Any


async def test_chat_builds_a_model_request_frame_with_allow_listed_headers_only(
    client: httpx.AsyncClient, session: Fake
) -> None:
    headers = {
        "Authorization": "Bearer sk-secret",
        "Cookie": "session=abc",
        "X-Api-Key": "sk-other",
        "Content-Type": "application/json",
        "Mcp-Session-Id": "s1",
    }
    await client.post(CHAT, content=BODY, headers=headers)
    [(channel, era, frame)] = session.exchanges
    assert (channel, era) == (Channel.MODEL, Era.OPENAI_CHAT)
    assert frame.channel is Channel.MODEL
    assert frame.direction is Direction.TO_UPSTREAM
    assert frame.kind is FrameKind.REQUEST
    assert frame.method == "POST /v1/chat/completions"
    assert frame.body == BODY
    assert frame.headers == (("content-type", "application/json"), ("mcp-session-id", "s1"))
    assert b"sk-secret" not in msgspec.json.encode(frame)


async def test_response_frame_becomes_the_http_response(client: httpx.AsyncClient, session: Fake) -> None:
    session.response = response_frame(
        429, b'{"error":{}}', (("content-type", "application/json"), ("retry-after", "3"), ("x-leak", "no"))
    )
    response = await client.post(CHAT, content=BODY)
    assert response.status_code == 429
    assert response.content == b'{"error":{}}'
    assert response.headers["retry-after"] == "3"
    assert "x-leak" not in response.headers


async def test_response_without_status_or_content_type_defaults_to_200_json(
    client: httpx.AsyncClient, session: Fake
) -> None:
    session.response = Frame(
        channel=Channel.MODEL, direction=Direction.TO_CLIENT, kind=FrameKind.RESPONSE, body=b"{}"
    )
    response = await client.post(CHAT, content=BODY)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/t/nope/v1/chat/completions"),
        ("GET", "/t/nope/v1/models"),
        ("POST", "/hub/nope/begin"),
        ("GET", "/hub/nope/info"),
    ],
)
async def test_unknown_token_is_404(client: httpx.AsyncClient, method: str, path: str) -> None:
    response = await client.request(method, path, content=b"{}")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "unknown_token"


async def test_body_over_the_limit_is_refused_by_content_length(
    client: httpx.AsyncClient, session: Fake
) -> None:
    response = await client.post(CHAT, content=b"x" * (MAX_BODY_BYTES + 1))
    assert response.status_code == 413
    assert session.exchanges == []


async def test_streamed_body_over_the_limit_is_refused(client: httpx.AsyncClient, session: Fake) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(9):
            yield b"x" * (1024 * 1024)

    response = await client.post(CHAT, content=chunks())
    assert response.status_code == 413
    assert session.exchanges == []


STREAM = (
    b'data: {"object":"chat.completion.chunk","choices":[{"index":0,"delta":{"content":"he"}}]}\n\n'
    b'data: {"object":"chat.completion.chunk","choices":[{"index":0,"delta":{"content":"llo"}}]}\n\n'
    b"data: [DONE]\n\n"
)


async def test_a_streaming_request_goes_through_the_pipeline_unchanged(
    client: httpx.AsyncClient, session: Fake
) -> None:
    session.response = response_frame(200, STREAM, (("content-type", "text/event-stream"),))
    body = BODY[:-1] + b',"stream":true,"stream_options":{"include_usage":true}}'
    async with client.stream("POST", CHAT, content=body) as response:
        received = [chunk async for chunk in response.aiter_raw()]
    [(_, _, frame)] = session.exchanges
    assert frame.body == body
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert b"".join(received) == STREAM


async def test_an_error_for_a_streaming_request_is_plain_json(
    client: httpx.AsyncClient, session: Fake
) -> None:
    session.response = response_frame(429, b'{"error":{"type":"rate_limit_error"}}', (("retry-after", "2"),))
    response = await client.post(CHAT, content=BODY[:-1] + b',"stream":true}')
    assert response.status_code == 429
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {"error": {"type": "rate_limit_error"}}


async def test_an_event_stream_with_an_error_status_is_sent_whole(
    client: httpx.AsyncClient, session: Fake
) -> None:
    session.response = response_frame(500, b"data: oops\n\n", (("content-type", "text/event-stream"),))
    response = await client.post(CHAT, content=BODY[:-1] + b',"stream":true}')
    assert (response.status_code, response.content) == (500, b"data: oops\n\n")
    assert "cache-control" not in response.headers


@pytest.mark.parametrize("stream", [b"false", b"null", b'"yes"'])
async def test_a_request_that_does_not_stream_goes_through(
    client: httpx.AsyncClient, session: Fake, stream: bytes
) -> None:
    response = await client.post(CHAT, content=BODY[:-1] + b',"stream":' + stream + b"}")
    assert response.status_code == 200
    assert len(session.exchanges) == 1


async def test_body_at_the_limit_is_accepted(client: httpx.AsyncClient, session: Fake) -> None:
    response = await client.post(CHAT, content=b"x" * MAX_BODY_BYTES)
    assert response.status_code == 200
    assert len(session.exchanges[0][2].body) == MAX_BODY_BYTES


async def test_infrastructure_error_is_502_and_reported(
    client: httpx.AsyncClient, session: Fake, registry: Fake
) -> None:
    error = ProviderError("groq: HTTP 503 after 3 attempts")
    session.response = error
    response = await client.post(CHAT, content=BODY)
    assert response.status_code == 502
    assert response.json() == {
        "error": {"message": str(error), "type": "upstream_error", "code": "infrastructure_error"}
    }
    assert registry.reported == [("tok", error)]


async def test_missing_response_is_an_infrastructure_error(
    client: httpx.AsyncClient, session: Fake, registry: Fake
) -> None:
    session.response = None
    response = await client.post(CHAT, content=BODY)
    assert response.status_code == 502
    [(token, error)] = registry.reported
    assert token == "tok"
    assert isinstance(error, InfrastructureError)


async def test_other_flightdeck_errors_end_the_request_without_a_report(
    client: httpx.AsyncClient, session: Fake, registry: Fake
) -> None:
    session.response = ReplayDivergenceError(3, {"field": "messages"})
    response = await client.post(CHAT, content=BODY)
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "ReplayDivergenceError"
    assert registry.reported == []


async def test_unexpected_crash_is_logged_reported_and_answered(
    client: httpx.AsyncClient, session: Fake, registry: Fake, caplog: pytest.LogCaptureFixture
) -> None:
    session.response = RuntimeError("boom")
    response = await client.post(CHAT, content=BODY)
    assert response.status_code == 500
    [(_, error)] = registry.reported
    assert isinstance(error, InfrastructureError)
    assert "RuntimeError" in str(error)
    assert any(record.exc_info for record in caplog.records)


async def test_models_lists_the_trajectory_model(client: httpx.AsyncClient) -> None:
    response = await client.get("/t/tok/v1/models")
    assert response.status_code == 200
    assert response.json() == {
        "object": "list",
        "data": [{"id": "simulated-v1", "object": "model", "created": 0, "owned_by": "flightdeck"}],
    }


async def test_wrong_method_is_405(client: httpx.AsyncClient) -> None:
    assert (await client.get(CHAT)).status_code == 405


async def test_hub_begin_returns_the_coordinators_ticket(client: httpx.AsyncClient, session: Fake) -> None:
    first = await client.post("/hub/tok/begin", json={"channel": "tool", "key": "k1"})
    second = await client.post("/hub/tok/begin", json={"channel": "model", "key": "k2"})
    assert msgspec.json.decode(first.content, type=StepTicket) == StepTicket(step=0, occurrence=0, vt_ms=0)
    assert second.json() == {"step": 1, "occurrence": 0, "vt_ms": 1000}
    assert session.coordinator.calls == [(Channel.TOOL, "k1"), (Channel.MODEL, "k2")]


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b'{"channel": "tool"}',
        b'{"channel": "fax", "key": "k"}',
        b'{"channel": "tool", "key": "k", "extra": 1}',
        b'{"channel": "tool", "key": "' + b"k" * 70_000 + b'"}',
    ],
)
async def test_hub_begin_rejects_malformed_requests(
    client: httpx.AsyncClient, session: Fake, body: bytes
) -> None:
    response = await client.post("/hub/tok/begin", content=body)
    assert response.status_code == 400
    assert session.coordinator.calls == []


async def test_hub_info_serves_the_registry_struct(client: httpx.AsyncClient, info: HubInfo) -> None:
    response = await client.get("/hub/tok/info")
    assert response.status_code == 200
    assert msgspec.json.decode(response.content, type=HubInfo) == info
    assert response.json()["mode"] == "record"


async def test_provider_upstream_forwards_to_the_provider() -> None:
    answer = response_frame(200, b"{}")
    seen: list[tuple[Context, Frame]] = []

    class Provider:
        name = "fake"

        async def complete(self, ctx: Context, request: Frame) -> Frame:
            seen.append((ctx, request))
            return answer

        async def aclose(self) -> None:
            return None

    ctx = Context(
        channel=Channel.MODEL,
        era=Era.OPENAI_CHAT,
        run_id="r",
        task_id="t",
        trial_index=0,
        step_index=0,
        virtual_time_ms=0,
    )
    request = Frame(
        channel=Channel.MODEL, direction=Direction.TO_UPSTREAM, kind=FrameKind.REQUEST, body=b"{}"
    )
    assert await ProviderUpstream(Provider()).forward(ctx, request) is answer
    assert seen == [(ctx, request)]


async def test_hub_incident_is_reported_as_a_tool_server_error(
    client: httpx.AsyncClient, registry: Fake
) -> None:
    response = await client.post("/hub/tok/incident", json={"message": "tool server exited"})
    assert response.status_code == 200
    [(token, error)] = registry.reported
    assert token == "tok"
    assert isinstance(error, ToolServerError)
    assert str(error) == "tool server exited"


@pytest.mark.parametrize("body", [b"{", b'{"message": "m", "extra": 1}', b"{}"])
async def test_hub_incident_rejects_malformed_requests(
    client: httpx.AsyncClient, registry: Fake, body: bytes
) -> None:
    response = await client.post("/hub/tok/incident", content=body)
    assert response.status_code == 400
    assert registry.reported == []


async def test_hub_incident_and_finish_need_a_known_token(client: httpx.AsyncClient) -> None:
    assert (await client.post("/hub/nope/incident", json={"message": "m"})).status_code == 404
    # The fake registry hosts no process-mode trajectories, so finish is unknown too.
    assert (await client.post("/hub/tok/finish", json={"status": "done"})).status_code == 404


class Finisher:
    """A registry that hosts process-mode trajectories (TrajectoryFinisher)."""

    def __init__(self) -> None:
        self.finished: list[tuple[str, FinalStatusBody | None]] = []

    def get(self, token: str) -> None:
        return None

    def info(self, token: str) -> None:
        return None

    def report_infrastructure_error(self, token: str, error: InfrastructureError) -> None:
        raise AssertionError("not expected")

    async def finish(self, token: str, final: FinalStatusBody | None) -> bytes | None:
        self.finished.append((token, final))
        return b'{"verdict":"pass"}' if token == "tok" else None


@pytest.fixture
async def finisher_client() -> AsyncIterator[tuple[httpx.AsyncClient, Finisher]]:
    finisher = Finisher()
    transport = httpx.ASGITransport(app=create_gateway_app(finisher))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as http:
        yield http, finisher


async def test_hub_finish_hands_the_final_status_to_the_host(
    finisher_client: tuple[httpx.AsyncClient, Finisher],
) -> None:
    client, finisher = finisher_client
    response = await client.post("/hub/tok/finish", content=b'{"status": "done", "summary": "s", "x": 1}')
    assert (response.status_code, response.json()) == (200, {"verdict": "pass"})
    empty = await client.post("/hub/tok/finish", content=b"")
    assert empty.status_code == 200
    assert (await client.post("/hub/other/finish", content=b"")).status_code == 404
    assert (await client.post("/hub/tok/finish", content=b'{"summary": 1}')).status_code == 400
    assert finisher.finished == [
        ("tok", FinalStatusBody(status="done", summary="s")),
        ("tok", None),
        ("other", None),
    ]


@pytest.mark.parametrize("host", ["127.0.0.1:8765", "localhost", "[::1]:9000", "flightdeck.local"])
async def test_loopback_host_names_are_answered(registry: Fake, host: str) -> None:
    transport = httpx.ASGITransport(app=create_gateway_app(registry))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as http:
        response = await http.get("/t/tok/v1/models", headers={"host": host})
    assert response.status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        {"host": "attacker.example:8765"},  # DNS rebinding: the page's own name
        {"host": "127.0.0.1.attacker.example"},
        {"host": "127.0.0.1:8765", "origin": "https://attacker.example"},  # cross-origin POST
        {"host": "127.0.0.1:8765", "origin": "null"},
    ],
)
async def test_requests_a_web_page_could_send_are_refused(
    registry: Fake, session: Fake, headers: dict[str, str]
) -> None:
    transport = httpx.ASGITransport(app=create_gateway_app(registry))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as http:
        response = await http.post(CHAT, content=BODY, headers=headers)
    assert response.status_code == 403
    assert session.exchanges == []
