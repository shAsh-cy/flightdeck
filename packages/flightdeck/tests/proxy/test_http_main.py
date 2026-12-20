"""run_http_proxy: joining the hub, serving on loopback, and every way it refuses to start."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx
import pytest

from flightdeck.contracts.errors import InfrastructureError
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.gateway.server import serve_gateway
from flightdeck.proxy.http_main import HttpProxyOptions, Listening, run_http_proxy
from flightdeck.proxy.relay import HubContext
from flightdeck_core.framing import make_frame
from flightdeck_core.local_callers import AsgiApp
from flightdeck_core.types import Channel, ContextFactory, Direction, Frame, Upstream

TOKEN = "trajectory-token"
LIST = b'{"jsonrpc":"2.0","id":3,"method":"tools/list","params":{}}'
ANSWER = b'{"jsonrpc":"2.0","id":3,"result":{"tools":[]}}'
HEADERS = {
    "content-type": "application/json",
    "accept": "application/json, text/event-stream",
    "mcp-protocol-version": "2026-07-28",
}


@dataclass
class Answering:
    """An Exchanger that answers every request, as a replayed trajectory would."""

    seen: list[Frame] = field(default_factory=list)

    async def exchange(self, request: Frame, context_for: ContextFactory) -> Frame | None:
        self.seen.append(request)
        return make_frame(Channel.TOOL, Direction.TO_CLIENT, ANSWER)


@dataclass
class Factory:
    exchanger: Answering = field(default_factory=Answering)
    joined: list[HubContext] = field(default_factory=list)
    error: Exception | None = None

    def __call__(self, hub: HubContext, upstream: Upstream, /) -> Answering:
        self.joined.append(hub)
        if self.error is not None:
            raise self.error
        return self.exchanger


async def _serve(app: AsgiApp, port: int, /) -> Listening:
    return await serve_gateway(app, port)


def options(
    hub_transport: httpx.ASGITransport,
    factory: Factory,
    until: Callable[[Listening], Awaitable[None]],
    **changes: object,
) -> HttpProxyOptions:
    values: dict[str, object] = {
        "upstream_url": "http://127.0.0.1:9/mcp",
        "hub_url": "http://127.0.0.1:8765",
        "token": TOKEN,
        "session_factory": factory,
        "serve": _serve,
        "until": until,
        "hub_transport": hub_transport,
    }
    values.update(changes)
    return HttpProxyOptions(**values)  # type: ignore[arg-type]


async def _never(listening: Listening) -> None:
    raise AssertionError("the proxy should not have started")


async def test_the_proxy_joins_the_trajectory_and_serves_until_told_to_stop(
    hub_transport: httpx.ASGITransport,
) -> None:
    factory, replies = Factory(), []

    async def client(listening: Listening) -> None:
        assert listening.url.startswith("http://127.0.0.1:")
        async with httpx.AsyncClient() as http:
            replies.append(await http.post(f"{listening.url}/mcp", content=LIST, headers=HEADERS))
            replies.append(
                await http.post(f"{listening.url}/mcp", content=LIST, headers={**HEADERS, "origin": "x"})
            )

    assert await run_http_proxy(options(hub_transport, factory, client)) == ExitCode.OK
    assert [hub.info.task for hub in factory.joined] == ["refunds-02"]
    assert (replies[0].status_code, replies[0].content) == (200, ANSWER)
    assert replies[1].status_code == 403
    assert [frame.body for frame in factory.exchanger.seen] == [LIST]


async def test_an_upstream_that_is_not_an_http_url_is_refused(hub_transport: httpx.ASGITransport) -> None:
    factory = Factory()
    code = await run_http_proxy(options(hub_transport, factory, _never, upstream_url="file:///tmp/x"))
    assert code == ExitCode.ERROR
    assert factory.joined == []


async def test_an_unknown_trajectory_is_refused(hub_transport: httpx.ASGITransport) -> None:
    factory = Factory()
    assert await run_http_proxy(options(hub_transport, factory, _never, token="other")) == ExitCode.ERROR
    assert factory.joined == []


@pytest.mark.parametrize("error", [InfrastructureError("port busy"), RuntimeError("bug")])
async def test_a_proxy_that_cannot_start_exits_with_an_error(
    hub_transport: httpx.ASGITransport, error: Exception
) -> None:
    assert await run_http_proxy(options(hub_transport, Factory(error=error), _never)) == ExitCode.ERROR
