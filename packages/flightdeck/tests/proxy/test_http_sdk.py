"""The Streamable HTTP proxy between a real MCP SDK client and a real MCP SDK server,
both on loopback, in both protocol eras and both response formats.

The proxy here is the core listener, a pipeline with a recording stage, and the
httpx upstream; process mode (hub, cassette, faults) is covered in
test_http_process.py.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import httpx
import mcp_types
import pytest
from mcp.client import Client
from mcp.server.mcpserver import Context as ToolContext
from mcp.server.mcpserver import MCPServer

from flightdeck.contracts.errors import ToolServerError
from flightdeck.gateway.server import RunningGateway, serve_gateway
from flightdeck.proxy.http_main import guarded
from flightdeck.proxy.http_upstream import HttpUpstream, upstream_client
from flightdeck_core.framing import classify
from flightdeck_core.http_listener import StreamableHttpListener
from flightdeck_core.local_callers import AsgiApp, Receive, Scope, Send
from flightdeck_core.pipeline import NoopPolicyStage, Pipeline
from flightdeck_core.streamable_http import CallScope
from flightdeck_core.types import (
    FORWARD,
    Channel,
    Context,
    Decision,
    Era,
    FaultRenderer,
    Frame,
    FrameKind,
    InjectedFault,
)

MODES = ["legacy", "2026-07-28", "auto"]


def build_server() -> MCPServer:
    server = MCPServer("flightdeck-http-demo")

    @server.tool()
    def add(a: int, b: int) -> int:
        """Add two integers."""
        return a + b

    @server.tool()
    async def slow(ctx: ToolContext) -> str:
        """Report progress once, then answer."""
        await ctx.report_progress(0.5, 1.0, "half way")
        return "done"

    return server


class WireTap:
    """ASGI middleware in front of the SDK server: the request bodies it received."""

    def __init__(self, app: AsgiApp) -> None:
        self.app = app
        self.bodies: list[bytes] = []
        self.methods: list[str] = []

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        self.methods.append(str(scope["method"]))
        chunks: list[bytes] = []

        async def tapped() -> dict[str, object]:
            message = await receive()
            if message["type"] == "http.request":
                chunks.append(message.get("body", b""))
                if not message.get("more_body", False) and scope["method"] == "POST":
                    self.bodies.append(b"".join(chunks))
            return message

        await self.app(scope, tapped, send)


@dataclass
class Recorder:
    """A cassette-slot stage that keeps every request and response it sees."""

    requests: list[Frame] = field(default_factory=list)
    responses: list[Frame] = field(default_factory=list)

    async def on_request(self, ctx: Context, frame: Frame) -> Decision:
        self.requests.append(frame)
        return FORWARD

    async def on_response(self, ctx: Context, request: Frame, response: Frame) -> Frame:
        self.responses.append(response)
        return response


class Identity:
    def redact_frame(self, frame: Frame) -> Frame:
        return frame


class NoFaults:
    def render(self, ctx: Context, request: Frame, fault: InjectedFault) -> Frame:
        raise AssertionError("no fault is rendered here")


async def numbered(frame: Frame) -> Context:
    return Context(
        channel=Channel.TOOL,
        era=Era.MCP_2025_11_25,
        run_id="r",
        task_id="t",
        trial_index=0,
        step_index=0,
        virtual_time_ms=0,
    )


@contextlib.asynccontextmanager
async def sdk_server(*, json_response: bool) -> AsyncIterator[tuple[str, WireTap]]:
    app = build_server().streamable_http_app(json_response=json_response)
    tap = WireTap(app)
    async with app.router.lifespan_context(app):
        running = await serve_gateway(tap, 0)
        try:
            yield f"{running.url}/mcp", tap
        finally:
            await running.aclose()


@dataclass
class Proxy:
    url: str
    recorder: Recorder
    running: RunningGateway


@contextlib.asynccontextmanager
async def proxy_to(upstream_url: str, renderer: FaultRenderer | None = None) -> AsyncIterator[Proxy]:
    calls, recorder = CallScope(), Recorder()
    upstream = HttpUpstream(upstream_url, calls, upstream_client())
    stages = [("policy", NoopPolicyStage()), ("cassette", recorder)]
    pipeline = Pipeline(stages, Identity(), upstream, renderer or NoFaults())
    listener = StreamableHttpListener(pipeline, numbered, calls, upstream)
    running = await serve_gateway(guarded(listener), 0)
    try:
        yield Proxy(f"{running.url}/mcp", recorder, running)
    finally:
        await running.aclose()
        await upstream.aclose()


def _text(result: mcp_types.CallToolResult) -> str:
    block = result.content[0]
    assert isinstance(block, mcp_types.TextContent)
    return block.text


@pytest.mark.parametrize("json_response", [False, True], ids=["sse", "json"])
@pytest.mark.parametrize("mode", MODES)
async def test_an_sdk_client_reaches_an_sdk_server_through_the_proxy(mode: str, json_response: bool) -> None:
    progress: list[float] = []

    async def on_progress(value: float, total: float | None, message: str | None) -> None:
        progress.append(value)

    async with sdk_server(json_response=json_response) as (url, tap), proxy_to(url) as proxy:
        async with Client(proxy.url, mode=mode) as client:
            tools = await client.list_tools()
            added = await client.call_tool("add", {"a": 2, "b": 3})
            slow = await client.call_tool("slow", {}, progress_callback=on_progress)
        assert sorted(tool.name for tool in tools.tools) == ["add", "slow"]
        assert (_text(added), _text(slow)) == ("5", "done")
    # Every frame the pipeline saw is exactly a body the server received (I10).
    assert [frame.body for frame in proxy.recorder.requests] == tap.bodies
    methods = [classify(frame.body).method for frame in proxy.recorder.requests]
    # The progress notification travels on the response's event stream, unrecorded.
    assert progress == ([] if json_response else [0.5])
    formats = {dict(frame.headers)["content-type"] for frame in proxy.recorder.responses}
    if mode == "legacy":
        assert methods[:2] == ["initialize", "notifications/initialized"]
        assert "DELETE" in tap.methods
        assert formats == ({"application/json"} if json_response else {"text/event-stream"})
    else:
        assert "initialize" not in methods
        assert "DELETE" not in tap.methods


async def test_the_upstream_reports_a_server_that_is_not_there() -> None:
    async with sdk_server(json_response=True) as (url, _):
        pass
    async with proxy_to(url) as proxy, httpx.AsyncClient() as http:
        response = await http.post(
            proxy.url,
            content=b'{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}',
            headers={
                "content-type": "application/json",
                "accept": "application/json, text/event-stream",
                "mcp-protocol-version": "2026-07-28",
            },
        )
    assert response.status_code == 502
    assert response.json()["id"] == 1
    assert ToolServerError.__name__ in response.json()["error"]["message"]


STATELESS_HEADERS = {
    "content-type": "application/json",
    "accept": "application/json, text/event-stream",
    "mcp-protocol-version": "2026-07-28",
    "mcp-method": "tools/list",
}


def _list_tools(version: str) -> bytes:
    meta = (
        f'{{"io.modelcontextprotocol/protocolVersion":"{version}",'
        '"io.modelcontextprotocol/clientCapabilities":{},'
        '"io.modelcontextprotocol/clientInfo":{"name":"t","version":"1"}}'
    )
    return f'{{"jsonrpc":"2.0","id":4,"method":"tools/list","params":{{"_meta":{meta}}}}}'.encode()


@pytest.mark.parametrize(
    ("header", "body_version", "code"),
    [("2026-07-28", "2099-01-01", -32020), ("2099-01-01", "2099-01-01", -32022)],
    ids=["header-mismatch", "unsupported-version"],
)
async def test_a_version_mismatch_is_the_servers_error_relayed_with_its_status(
    header: str, body_version: str, code: int
) -> None:
    body = _list_tools(body_version)
    async with (
        sdk_server(json_response=True) as (url, tap),
        proxy_to(url) as proxy,
        httpx.AsyncClient() as http,
    ):
        headers = {**STATELESS_HEADERS, "mcp-protocol-version": header}
        reply = await http.post(proxy.url, content=body, headers=headers)
    assert reply.status_code == 400
    assert reply.json()["id"] == 4
    assert reply.json()["error"]["code"] == code
    assert tap.bodies == [body]
    [recorded] = proxy.recorder.responses
    assert (recorded.status, recorded.body) == (400, reply.content)
    assert ("mcp-protocol-version", header) in proxy.recorder.requests[0].headers


async def test_an_unknown_message_is_forwarded_unchanged_and_the_answer_relayed() -> None:
    batch = b'[{"jsonrpc":"2.0","id":1,"method":"tools/list"}]'
    async with (
        sdk_server(json_response=True) as (url, tap),
        proxy_to(url) as proxy,
        httpx.AsyncClient() as http,
    ):
        direct = await http.post(url, content=batch, headers=STATELESS_HEADERS)
        reply = await http.post(proxy.url, content=batch, headers=STATELESS_HEADERS)
    assert tap.bodies == [batch, batch]
    [frame] = proxy.recorder.requests
    assert (frame.kind, frame.body) == (FrameKind.UNKNOWN, batch)
    assert (reply.status_code, reply.content) == (direct.status_code, direct.content)


@pytest.mark.parametrize(
    "headers",
    [{"host": "attacker.example"}, {"origin": "https://attacker.example"}, {"origin": "null"}],
)
async def test_the_proxy_listener_refuses_what_a_web_page_could_send(headers: dict[str, str]) -> None:
    async with (
        sdk_server(json_response=True) as (url, tap),
        proxy_to(url) as proxy,
        httpx.AsyncClient() as http,
    ):
        reply = await http.post(
            proxy.url, content=_list_tools("2026-07-28"), headers={**STATELESS_HEADERS, **headers}
        )
    assert reply.status_code == 403
    assert reply.json()["error"]["message"] == "requests from web pages are refused"
    assert proxy.recorder.requests == []
    assert tap.bodies == []
