"""serve_gateway: real uvicorn on loopback, port 0, refusal of other hosts."""

from __future__ import annotations

import json
import socket
from typing import Any

import httpx
import pytest
import uvicorn

from flightdeck.contracts.errors import ConfigError, InfrastructureError
from flightdeck.gateway import create_gateway_app, serve_gateway
from flightdeck.providers.http import response_frame

type Fake = Any


async def test_serves_on_loopback_with_a_free_port(registry: Fake, session: Fake) -> None:
    running = await serve_gateway(create_gateway_app(registry), 0)
    try:
        assert running.port > 0
        assert running.url == f"http://127.0.0.1:{running.port}"
        async with httpx.AsyncClient(base_url=running.url) as http:
            models = await http.get("/t/tok/v1/models")
            chat = await http.post(
                "/t/tok/v1/chat/completions",
                content=b"{}",
                headers={"authorization": "Bearer sk-secret", "content-type": "application/json"},
            )
    finally:
        await running.aclose()
    assert models.json()["data"][0]["id"] == "simulated-v1"
    assert chat.status_code == 200
    assert "date" not in chat.headers
    assert "server" not in chat.headers
    assert session.exchanges[0][2].headers == (("content-type", "application/json"),)
    assert running.task.done()


async def test_a_stream_is_sent_over_loopback_as_chunked_events(registry: Fake, session: Fake) -> None:
    events = [b'data: {"choices":[{"index":0,"delta":{"content":"%d"}}]}\n\n' % i for i in range(5)]
    stream = b"".join(events) + b"data: [DONE]\n\n"
    session.response = response_frame(200, stream, (("content-type", "text/event-stream"),))
    running = await serve_gateway(create_gateway_app(registry), 0)
    try:
        async with (
            httpx.AsyncClient(base_url=running.url) as http,
            http.stream("POST", "/t/tok/v1/chat/completions", content=b'{"stream":true}') as response,
        ):
            lines = [line async for line in response.aiter_lines()]
    finally:
        await running.aclose()
    assert response.headers["transfer-encoding"] == "chunked"
    assert response.headers["content-type"].startswith("text/event-stream")
    data = [line.removeprefix("data: ") for line in lines if line]
    assert data[-1] == "[DONE]"
    assert [json.loads(item)["choices"][0]["delta"]["content"] for item in data[:-1]] == list("01234")


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "localhost", "192.168.1.10"])
async def test_refuses_any_host_but_loopback(registry: Fake, host: str) -> None:
    with pytest.raises(ConfigError, match=r"127\.0\.0\.1 only"):
        await serve_gateway(create_gateway_app(registry), 0, host=host)


async def test_busy_port_is_an_infrastructure_error(registry: Fake) -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        with pytest.raises(InfrastructureError, match="cannot listen"):
            await serve_gateway(create_gateway_app(registry), taken.getsockname()[1])


async def test_server_that_stops_during_startup_is_an_infrastructure_error(
    registry: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def stop_at_once(self: uvicorn.Server, sockets: list[socket.socket] | None = None) -> None:
        return None

    monkeypatch.setattr(uvicorn.Server, "serve", stop_at_once)
    with pytest.raises(InfrastructureError, match="stopped during startup"):
        await serve_gateway(create_gateway_app(registry), 0)


def test_the_listening_socket_is_tcp_so_responses_are_not_delayed() -> None:
    """asyncio sets TCP_NODELAY only on sockets whose proto is IPPROTO_TCP."""
    import socket

    from flightdeck.gateway.server import _bind

    sock = _bind("127.0.0.1", 0)
    try:
        assert sock.proto == socket.IPPROTO_TCP
    finally:
        sock.close()
