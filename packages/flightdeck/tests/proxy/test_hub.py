"""HubCoordinator and fetch_hub_info against the real gateway app through httpx.ASGITransport."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from flightdeck.contracts.errors import ConfigError, InfrastructureError, ToolServerError
from flightdeck.contracts.ports import StepTicket
from flightdeck.proxy import HubCoordinator, HubIncidents, fetch_hub_info, hub_client
from flightdeck_core.types import Channel

TOKEN = "trajectory-token"
HUB = "http://127.0.0.1:8765"


async def test_coordinator_gets_tickets_from_the_gateway_in_order(
    hub_transport: httpx.ASGITransport, registry: Any
) -> None:
    async with hub_client(HUB, hub_transport) as client:
        coordinator = HubCoordinator(client, TOKEN)
        first = await coordinator.begin(Channel.TOOL, "k1")
        second = await coordinator.begin(Channel.MODEL, "k2")
        third = await coordinator.begin(Channel.TOOL, "k1")
    assert first == StepTicket(step=0, occurrence=0, vt_ms=0)
    assert second == StepTicket(step=1, occurrence=0, vt_ms=0)
    assert third == StepTicket(step=2, occurrence=1, vt_ms=0)
    assert registry.session.coordinator.calls == [
        (Channel.TOOL, "k1"),
        (Channel.MODEL, "k2"),
        (Channel.TOOL, "k1"),
    ]


async def test_fetch_hub_info_decodes_what_the_gateway_serves(hub_transport: httpx.ASGITransport) -> None:
    async with hub_client(HUB, hub_transport) as client:
        info = await fetch_hub_info(client, TOKEN)
    assert info.mode == "replay"
    assert info.spool_path == "spool/tool.jsonl"
    assert info.eligible == ("issue_refund",)
    assert (info.seed, info.subject, info.task, info.trial) == (3, "refunds", "refunds-02", 1)


async def test_unknown_token_is_an_infrastructure_error(hub_transport: httpx.ASGITransport) -> None:
    async with hub_client(HUB, hub_transport) as client:
        with pytest.raises(InfrastructureError, match="HTTP 404"):
            await fetch_hub_info(client, "wrong")
        with pytest.raises(InfrastructureError, match="HTTP 404"):
            await HubCoordinator(client, "wrong").begin(Channel.TOOL, "k")


async def test_unreachable_hub_is_an_infrastructure_error() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    async with hub_client(HUB, httpx.MockTransport(refuse)) as client:
        with pytest.raises(InfrastructureError, match="unreachable: ConnectError"):
            await HubCoordinator(client, TOKEN).begin(Channel.TOOL, "k")


async def test_malformed_reply_is_an_infrastructure_error() -> None:
    def junk(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"step": "zero"})

    async with hub_client(HUB, httpx.MockTransport(junk)) as client:
        with pytest.raises(InfrastructureError, match="malformed"):
            await HubCoordinator(client, TOKEN).begin(Channel.TOOL, "k")


@pytest.mark.parametrize(
    "url", ["https://127.0.0.1:8765", "http://10.0.0.5:8765", "http://gateway.example.com", "nonsense"]
)
def test_hub_must_be_plain_http_on_loopback(url: str) -> None:
    with pytest.raises(ConfigError, match="hub URL"):
        hub_client(url)


async def test_localhost_is_loopback() -> None:
    async with hub_client("http://localhost:1") as client:
        assert client.base_url == httpx.URL("http://localhost:1")


async def test_incidents_reach_the_registry_as_tool_server_errors(
    hub_transport: httpx.ASGITransport, registry: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    reported: list[tuple[str, InfrastructureError]] = []
    monkeypatch.setattr(registry, "report_infrastructure_error", lambda t, e: reported.append((t, e)))
    async with hub_client(HUB, hub_transport) as client:
        await HubIncidents(client, TOKEN).report("tool server: exited mid-call")
        with pytest.raises(InfrastructureError, match="HTTP 404"):
            await HubIncidents(client, "unknown").report("lost")
    [(token, error)] = reported
    assert (token, str(error)) == (TOKEN, "tool server: exited mid-call")
    assert isinstance(error, ToolServerError)
