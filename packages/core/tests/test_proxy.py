"""ProxySession and TransportUpstream over in-memory transports with a scripted server."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from types import SimpleNamespace

import pytest

from flightdeck_core.errors import TransportClosedError
from flightdeck_core.framing import classify
from flightdeck_core.pipeline import NoopPolicyStage, Pipeline
from flightdeck_core.proxy import ProxySession, TransportUpstream, run_proxy
from flightdeck_core.transports import memory_pair
from flightdeck_core.types import FrameKind, Transport, Upstream

type Reply = Callable[[bytes, Transport], Awaitable[None]]


def _request(message_id: int | str, method: str = "tools/call") -> bytes:
    rendered = f'"{message_id}"' if isinstance(message_id, str) else str(message_id)
    return f'{{"jsonrpc":"2.0","id":{rendered},"method":"{method}"}}'.encode()


def _response(message_id: int | str, text: str = "ok") -> bytes:
    rendered = f'"{message_id}"' if isinstance(message_id, str) else str(message_id)
    return f'{{"jsonrpc":"2.0","id":{rendered},"result":{{"text":"{text}"}}}}'.encode()


async def _echo_ids(body: bytes, server: Transport) -> None:
    info = classify(body)
    if info.kind is FrameKind.REQUEST:
        await server.write_message(_response(info.id))  # type: ignore[arg-type]


async def _fake_server(server: Transport, received: list[bytes], reply: Reply) -> None:
    while (body := await server.read_message()) is not None:
        received.append(body)
        await reply(body, server)
    await server.aclose()


class Harness:
    """Client transport <-> ProxySession/Pipeline/TransportUpstream <-> scripted server."""

    def __init__(self, kit: SimpleNamespace, reply: Reply = _echo_ids, handler=None) -> None:
        self.client, client_proxy = memory_pair()
        server_proxy, self.server = memory_pair()
        self.upstream = TransportUpstream(server_proxy, client_proxy, on_server_message=handler)
        self.contexts = kit.ContextRecorder()
        pipeline = Pipeline(
            [("policy", NoopPolicyStage())], kit.IdentityRedactor(), self.upstream, kit.ErrorRenderer()
        )
        self.session = ProxySession(client_proxy, pipeline, self.contexts)
        self.received: list[bytes] = []
        self.reply = reply

    async def run(self, messages: list[bytes], expected_replies: int) -> list[bytes]:
        async with asyncio.TaskGroup() as group:
            group.create_task(_fake_server(self.server, self.received, self.reply))
            proxy = group.create_task(run_proxy(self.session, self.upstream))
            for message in messages:
                await self.client.write_message(message)
            replies = [await self.client.read_message() for _ in range(expected_replies)]
            await self.client.aclose()
            await proxy
        return [reply for reply in replies if reply is not None]


async def test_requests_notifications_and_unknown_frames_are_forwarded_unchanged(
    kit: SimpleNamespace,
) -> None:
    harness = Harness(kit)
    messages = [
        b'{"jsonrpc":"2.0","method":"notifications/initialized"}',
        _request(1),
        b"{not json",
        b'[{"jsonrpc":"2.0","id":9,"method":"ping"}]',
        _request("a"),
    ]
    replies = await harness.run(messages, 2)
    assert harness.received == messages
    assert sorted(replies) == sorted([_response(1), _response("a")])
    assert isinstance(harness.upstream, Upstream)
    assert [frame.kind for frame in harness.contexts.seen] == [
        FrameKind.NOTIFICATION,
        FrameKind.REQUEST,
        FrameKind.UNKNOWN,
        FrameKind.UNKNOWN,
        FrameKind.REQUEST,
    ]


async def test_responses_are_written_as_each_completes(kit: SimpleNamespace) -> None:
    held: list[bytes] = []

    async def answer_in_reverse(body: bytes, server: Transport) -> None:
        held.append(body)
        if len(held) == 3:
            for request in reversed(held):
                await server.write_message(_response(classify(request).id))  # type: ignore[arg-type]

    harness = Harness(kit, answer_in_reverse)
    replies = await harness.run([_request(1), _request(2), _request(3)], 3)
    assert replies == [_response(3), _response(2), _response(1)]


async def test_server_messages_that_match_nothing_go_to_the_client(kit: SimpleNamespace) -> None:
    server_request = b'{"jsonrpc":"2.0","id":"s1","method":"sampling/createMessage"}'
    progress = b'{"jsonrpc":"2.0","method":"notifications/progress","params":{"progress":1}}'
    stray = _response(99)

    async def chatty(body: bytes, server: Transport) -> None:
        if classify(body).kind is FrameKind.REQUEST:
            for message in (progress, server_request, stray):
                await server.write_message(message)
            await _echo_ids(body, server)

    harness = Harness(kit, chatty)
    client_answer = b'{"jsonrpc":"2.0","id":"s1","result":{"role":"assistant"}}'
    replies = await harness.run([_request(1)], 4)
    assert replies == [progress, server_request, stray, _response(1)]
    harness2 = Harness(kit, chatty)
    await harness2.run([_request(1), client_answer], 4)
    assert harness2.received[1] == client_answer


async def test_custom_server_message_handler(kit: SimpleNamespace) -> None:
    seen: list[bytes] = []

    async def handler(body: bytes) -> None:
        seen.append(body)

    note = b'{"jsonrpc":"2.0","method":"notifications/message"}'

    async def notify_first(body: bytes, server: Transport) -> None:
        await server.write_message(note)
        await _echo_ids(body, server)

    harness = Harness(kit, notify_first, handler=handler)
    assert await harness.run([_request(1)], 1) == [_response(1)]
    assert seen == [note]


async def test_reused_ids_are_matched_first_in_first_out(kit: SimpleNamespace) -> None:
    held: list[bytes] = []

    async def answer_both(body: bytes, server: Transport) -> None:
        held.append(body)
        if len(held) == 2:
            await server.write_message(_response(5, "first"))
            await server.write_message(_response(5, "second"))

    harness = Harness(kit, answer_both)
    replies = await harness.run([_request(5), _request(5)], 2)
    assert sorted(replies) == sorted([_response(5, "first"), _response(5, "second")])


async def test_server_end_fails_pending_and_later_requests(kit: SimpleNamespace) -> None:
    client, _ = memory_pair()
    server_proxy, server = memory_pair()
    upstream = TransportUpstream(server_proxy, client)
    pump = asyncio.create_task(upstream.run())
    pending = asyncio.create_task(upstream.forward(kit.context(), kit.tool_frame(_request(1))))
    assert await server.read_message() == _request(1)
    await server.aclose()
    with pytest.raises(TransportClosedError):
        await pending
    await pump
    with pytest.raises(TransportClosedError):
        await upstream.forward(kit.context(), kit.tool_frame(_request(2)))


async def test_cancelled_request_forgets_its_waiter(kit: SimpleNamespace) -> None:
    client_proxy, client = memory_pair()
    server_proxy, server = memory_pair()
    upstream = TransportUpstream(server_proxy, client_proxy)
    pump = asyncio.create_task(upstream.run())
    pending = asyncio.create_task(upstream.forward(kit.context(), kit.tool_frame(_request(1))))
    assert await server.read_message() == _request(1)
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    await server.write_message(_response(1))
    assert await client.read_message() == _response(1)
    await server.aclose()
    await pump


async def test_server_messages_after_the_client_left_are_dropped(kit: SimpleNamespace) -> None:
    client_proxy, client = memory_pair()
    server_proxy, server = memory_pair()
    upstream = TransportUpstream(server_proxy, client_proxy)
    pump = asyncio.create_task(upstream.run())
    await client.aclose()
    await server.write_message(b'{"jsonrpc":"2.0","method":"notifications/message"}')
    await server.aclose()
    await pump


async def test_exchanger_errors_end_the_session(kit: SimpleNamespace) -> None:
    class Broken:
        async def exchange(self, request, context_for):
            raise RuntimeError("stage failed")

    client, client_proxy = memory_pair()
    session = ProxySession(client_proxy, Broken(), kit.ContextRecorder())
    await client.write_message(_request(1))
    with pytest.raises(ExceptionGroup) as raised:
        await session.run()
    assert raised.group_contains(RuntimeError, match="stage failed")


async def test_response_to_a_client_that_left_is_dropped(kit: SimpleNamespace) -> None:
    release = asyncio.Event()

    async def slow(body: bytes, server: Transport) -> None:
        await release.wait()
        await _echo_ids(body, server)

    harness = Harness(kit, slow)
    async with asyncio.TaskGroup() as group:
        group.create_task(_fake_server(harness.server, harness.received, harness.reply))
        proxy = group.create_task(run_proxy(harness.session, harness.upstream))
        await harness.client.write_message(_request(1))
        await asyncio.sleep(0)
        await harness.client.aclose()
        release.set()
        await proxy
    assert harness.received == [_request(1)]
