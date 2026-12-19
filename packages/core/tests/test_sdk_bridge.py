"""SDK clients and servers over core transports, through the proxy, in both eras."""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import anyio
import mcp_types
import pytest
from mcp.client import Client
from mcp.shared.message import SessionMessage

from flightdeck_core.framing import classify
from flightdeck_core.pipeline import NoopPolicyStage, Pipeline
from flightdeck_core.proxy import ProxySession, TransportUpstream, run_proxy
from flightdeck_core.sdk_bridge import ClientTransport, serve
from flightdeck_core.transports import memory_pair, spawn_stdio
from flightdeck_core.types import FrameKind, Transport

SERVER_SCRIPT = Path(__file__).with_name("mcp_demo_server.py")
MODES = ["legacy", "2026-07-28", "auto"]


def _demo() -> ModuleType:
    spec = importlib.util.spec_from_file_location("mcp_demo_server", SERVER_SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Tap:
    """Records every message that passes through a transport, in both directions."""

    def __init__(self, inner: Transport) -> None:
        self.inner = inner
        self.written: list[bytes] = []
        self.read: list[bytes] = []

    async def read_message(self) -> bytes | None:
        message = await self.inner.read_message()
        if message is not None:
            self.read.append(message)
        return message

    async def write_message(self, message: bytes) -> None:
        self.written.append(message)
        await self.inner.write_message(message)

    async def aclose(self) -> None:
        await self.inner.aclose()


def _proxy(kit: SimpleNamespace, client_side: Transport, server_side: Transport) -> tuple:
    upstream = TransportUpstream(server_side, client_side)
    pipeline = Pipeline(
        [("policy", NoopPolicyStage()), ("cassette", NoopPolicyStage()), ("faults", NoopPolicyStage())],
        kit.IdentityRedactor(),
        upstream,
        kit.ErrorRenderer(),
    )
    return ProxySession(client_side, pipeline, kit.ContextRecorder()), upstream


async def _use_tools(client: Client) -> tuple[list[str], str, str]:
    tools = await client.list_tools()
    added = await client.call_tool("add", {"a": 2, "b": 3})
    shouted = await client.call_tool("shout", {"text": "café"})
    texts = [
        block.text for block in (*added.content, *shouted.content) if isinstance(block, mcp_types.TextContent)
    ]
    return sorted(tool.name for tool in tools.tools), texts[0], texts[1]


@pytest.mark.parametrize("mode", MODES)
async def test_sdk_client_through_the_proxy_to_an_sdk_server(kit: SimpleNamespace, mode: str) -> None:
    client_sdk, client_proxy = memory_pair()
    server_proxy, server_sdk = memory_pair()
    client_tap, server_tap = Tap(client_sdk), Tap(server_sdk)
    session, upstream = _proxy(kit, client_proxy, server_proxy)
    async with asyncio.TaskGroup() as group:
        group.create_task(serve(_demo().build_server(), server_tap))
        group.create_task(run_proxy(session, upstream))
        async with Client(ClientTransport(client_tap), mode=mode) as client:
            assert await _use_tools(client) == (["add", "shout"], "5", "CAFÉ")
    assert server_tap.read == client_tap.written
    assert client_tap.read == server_tap.written
    first = classify(client_tap.written[0])
    expected_first = {"legacy": "initialize", "2026-07-28": "tools/list", "auto": "server/discover"}[mode]
    assert first.method == expected_first
    hints = {
        classify(body).era_hint for body in client_tap.written if classify(body).kind is FrameKind.REQUEST
    }
    assert hints == ({"2025-11-25", None} if mode == "legacy" else {"2026-07-28"})


async def test_serve_answers_malformed_requests_like_stdio(kit: SimpleNamespace) -> None:
    client, server_side = memory_pair()
    task = asyncio.create_task(serve(_demo().build_server(), server_side))
    await client.write_message(b'{"jsonrpc":"2.0","id":7,"method":5}')
    reply = await client.read_message()
    assert reply is not None
    assert classify(reply).kind is FrameKind.RESPONSE
    assert b'"id":7' in reply
    assert b'"code":-32600' in reply
    await client.aclose()
    await task


async def test_client_transport_parses_lines_and_reports_bad_ones() -> None:
    core, peer = memory_pair()
    async with ClientTransport(core) as (read_stream, write_stream):
        await peer.write_message(b'{"jsonrpc":"2.0","id":1,"result":{}}')
        received = await read_stream.receive()
        assert isinstance(received, SessionMessage)
        assert isinstance(received.message, mcp_types.JSONRPCResponse)
        await peer.write_message(b"{not json")
        assert isinstance(await read_stream.receive(), Exception)
        ping = mcp_types.JSONRPCRequest(jsonrpc="2.0", id=3, method="ping")
        await write_stream.send(SessionMessage(ping))
        assert await peer.read_message() == b'{"jsonrpc":"2.0","id":3,"method":"ping"}'
    assert await peer.read_message() is None


async def test_client_transport_ends_reads_when_the_core_transport_is_gone() -> None:
    core, peer = memory_pair()
    async with ClientTransport(core) as (read_stream, write_stream):
        await peer.aclose()
        ping = mcp_types.JSONRPCRequest(jsonrpc="2.0", id=1, method="ping")
        await write_stream.send(SessionMessage(ping))
        with pytest.raises(anyio.EndOfStream):
            await read_stream.receive()


def _child_env() -> dict[str, str]:
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}


@pytest.mark.slow
async def test_sdk_client_through_the_proxy_to_a_real_stdio_subprocess(kit: SimpleNamespace) -> None:
    server, child = await spawn_stdio([sys.executable, "-I", str(SERVER_SCRIPT)], _child_env(), cwd=None)
    client_sdk, client_proxy = memory_pair()
    session, upstream = _proxy(kit, client_proxy, server)
    async with asyncio.TaskGroup() as group:
        group.create_task(run_proxy(session, upstream))
        async with Client(ClientTransport(client_sdk), mode="legacy") as client:
            assert await _use_tools(client) == (["add", "shout"], "5", "CAFÉ")
    assert await asyncio.wait_for(child.wait(), 10) == 0


# (line, whether the server answers it). The malformed request is answered by
# the transport loop itself; the notification is not answered at all.
SCRIPTED_INPUT = [
    (
        b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25",'
        b'"capabilities":{},"clientInfo":{"name":"t","version":"1"}}}',
        True,
    ),
    (b'{"jsonrpc":"2.0","method":"notifications/initialized"}', False),
    (b'{"jsonrpc":"2.0","id":2,"method":"tools/list"}', True),
    (
        b'{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"shout","arguments":{"text":"\\u00e9"}}}',
        True,
    ),
    (b'{"jsonrpc":"2.0","id":4,"method":5}', True),
    (b'{"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"missing","arguments":{}}}', True),
]


async def _scripted_exchange(transport: Transport) -> list[bytes]:
    replies = []
    for line, answered in SCRIPTED_INPUT:
        await transport.write_message(line)
        if answered:
            reply = await asyncio.wait_for(transport.read_message(), 10)
            assert reply is not None
            replies.append(reply)
    await transport.aclose()
    return replies


@pytest.mark.slow
async def test_serve_writes_the_same_bytes_as_real_stdio() -> None:
    real, child = await spawn_stdio([sys.executable, "-I", str(SERVER_SCRIPT)], _child_env(), cwd=None)
    from_real = await _scripted_exchange(real)
    assert await asyncio.wait_for(child.wait(), 10) == 0
    client, server_side = memory_pair()
    task = asyncio.create_task(serve(_demo().build_server(), server_side))
    from_bridge = await _scripted_exchange(client)
    await task
    assert len(from_real) == 5
    assert from_bridge == from_real
