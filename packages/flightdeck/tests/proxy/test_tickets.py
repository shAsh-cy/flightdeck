"""TicketLine and join_hub against a gateway served on loopback, and against broken peers."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import pytest

from flightdeck.contracts.errors import ConfigError, InfrastructureError
from flightdeck.contracts.ports import StepTicket
from flightdeck.gateway import RunningGateway, create_gateway_app, serve_gateway
from flightdeck.proxy import HubCoordinator, TicketLine, join_hub, tickets
from flightdeck_core.types import Channel

TOKEN = "trajectory-token"
TICKET = b'{"step":4,"occurrence":0,"vt_ms":0}'

type Answer = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


@pytest.fixture
async def gateway(registry: Any) -> AsyncIterator[RunningGateway]:
    running = await serve_gateway(create_gateway_app(registry), 0)
    yield running
    await running.aclose()


@asynccontextmanager
async def peer(answer: Answer) -> AsyncIterator[str]:
    """A server that treats each connection with ``answer`` and then closes it."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await answer(reader, writer)
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    try:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    finally:
        server.close()


async def read_request(reader: asyncio.StreamReader) -> bytes:
    head = await reader.readuntil(b"\r\n\r\n")
    length = int(head.lower().partition(b"content-length: ")[2].partition(b"\r\n")[0])
    return head + await reader.readexactly(length)


def reply(body: bytes, status: str = "200 OK") -> bytes:
    return b"HTTP/1.1 %b\r\nContent-Length: %d\r\n\r\n%b" % (status.encode(), len(body), body)


async def test_tickets_come_from_the_gateway_in_the_order_asked(
    gateway: RunningGateway, registry: Any
) -> None:
    line = TicketLine(gateway.url, TOKEN)
    asked = [line.begin(Channel.TOOL, f"k{number % 3}") for number in range(12)]
    issued = await asyncio.gather(*asked)
    await line.aclose()
    assert [ticket.step for ticket in issued] == list(range(12))
    assert issued[3] == StepTicket(step=3, occurrence=1, vt_ms=0)
    assert registry.session.coordinator.calls == [(Channel.TOOL, f"k{n % 3}") for n in range(12)]


async def test_an_unknown_token_is_an_infrastructure_error(gateway: RunningGateway) -> None:
    line = TicketLine(gateway.url, "no/such token")
    with pytest.raises(InfrastructureError, match="HTTP 404"):
        await line.begin(Channel.TOOL, "k")
    await line.aclose()


async def test_one_connection_serves_every_ticket_and_a_closed_one_is_replaced() -> None:
    connections: list[int] = []

    async def two_answers(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        connections.append(0)
        for _ in range(2):
            request = await read_request(reader)
            assert request.startswith(b"POST /hub/trajectory-token/begin HTTP/1.1\r\nhost: 127.0.0.1:")
            assert request.endswith(b'\r\n\r\n{"channel":"tool","key":"k"}')
            connections[-1] += 1
            writer.write(reply(TICKET))
            await writer.drain()

    async with peer(two_answers) as url:
        line = TicketLine(url, TOKEN)
        for _ in range(4):
            assert (await line.begin(Channel.TOOL, "k")).step == 4
            await asyncio.sleep(0.02)  # lets the close of a finished connection arrive
        await line.aclose()
    assert connections == [2, 2]


async def test_a_lost_answer_is_an_error_and_the_request_is_not_sent_again() -> None:
    requests: list[bytes] = []

    async def hang_up(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        requests.append(await read_request(reader))

    async with peer(hang_up) as url:
        line = TicketLine(url, TOKEN)
        with pytest.raises(InfrastructureError, match="unreachable: IncompleteReadError"):
            await line.begin(Channel.TOOL, "k")
    assert len(requests) == 1
    with pytest.raises(InfrastructureError, match="unreachable: ConnectionRefusedError"):
        await line.begin(Channel.TOOL, "k")


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (b"SSH-2.0-OpenSSH\r\n\r\n", "not a ticket"),
        (b"HTTP/1.1 200 OK\r\n\r\n", "not a ticket"),
        (b"HTTP/1.1 200 OK\r\ncontent-length: 999999999\r\n\r\n", "not a ticket"),
        (reply(b'{"step":"zero"}'), "malformed"),
        (reply(b"{}", "500 Internal Server Error"), "HTTP 500"),
    ],
)
async def test_answers_that_are_not_tickets_are_infrastructure_errors(answer: bytes, message: str) -> None:
    async def send(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await read_request(reader)
        writer.write(answer)
        await writer.drain()

    async with peer(send) as url:
        line = TicketLine(url, TOKEN)
        with pytest.raises(InfrastructureError, match=message):
            await line.begin(Channel.TOOL, "k")
        await line.aclose()


async def test_a_gateway_that_never_answers_is_given_up_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tickets, "TIMEOUT_S", 0.05)
    release = asyncio.Event()

    async def hold(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await release.wait()

    async with peer(hold) as url:
        line = TicketLine(url, TOKEN)
        with pytest.raises(InfrastructureError, match="unreachable: TimeoutError"):
            await line.begin(Channel.TOOL, "k")
        release.set()


async def test_joining_uses_the_ticket_line_unless_a_transport_is_given(
    gateway: RunningGateway, hub_transport: Any
) -> None:
    async with join_hub(gateway.url, TOKEN) as hub:
        assert isinstance(hub.coordinator, TicketLine)
        assert hub.info.task == "refunds-02"
        assert (await hub.coordinator.begin(Channel.TOOL, "k")).step == 0
    async with join_hub("http://127.0.0.1:8765", TOKEN, hub_transport) as hub:
        assert isinstance(hub.coordinator, HubCoordinator)
        assert (await hub.coordinator.begin(Channel.TOOL, "k")).step == 1


def test_the_hub_must_be_on_loopback() -> None:
    with pytest.raises(ConfigError, match="hub URL"):
        TicketLine("http://10.0.0.5:8765", TOKEN)
