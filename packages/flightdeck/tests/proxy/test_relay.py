"""RelaySession with in-memory transports and fake stages."""

from __future__ import annotations

import asyncio

import pytest

from flightdeck.contracts.cassette import Mode
from flightdeck.proxy import (
    Handlers,
    HubContext,
    HubInfo,
    MessageSink,
    PassThrough,
    RelaySession,
    relay_sessions,
)

INFO = HubInfo(
    run_id="r",
    mode=Mode.RECORD,
    cassette_dir="c",
    spool_path="s",
    fault_plan_path=None,
    plan_hash="p",
    seed=0,
    subject="catalog",
    task="catalog-01",
    trial=0,
    eligible=(),
    model="m",
)


class Pipe:
    """One side of an in-memory stdio connection."""

    def __init__(self, incoming: list[bytes] | None = None, *, hang_at_end: bool = False) -> None:
        self.inbox: asyncio.Queue[bytes | None] = asyncio.Queue()
        for message in incoming or []:
            self.inbox.put_nowait(message)
        if not hang_at_end:
            self.inbox.put_nowait(None)
        self.written: list[bytes] = []
        self.write_closed = False
        self.closed = False

    async def read_message(self) -> bytes | None:
        return await self.inbox.get()

    async def write_message(self, message: bytes) -> None:
        self.written.append(message)

    async def close_write(self) -> None:
        self.write_closed = True

    async def aclose(self) -> None:
        self.closed = True


class EchoServer(Pipe):
    """A tool server that answers each message with a fixed prefix, and ends after the client hangs up."""

    def __init__(self, *, ignore_eof: bool = False) -> None:
        super().__init__(hang_at_end=True)
        self.ignore_eof = ignore_eof

    async def write_message(self, message: bytes) -> None:
        await super().write_message(message)
        self.inbox.put_nowait(b"echo:" + message)

    async def close_write(self) -> None:
        await super().close_write()
        if not self.ignore_eof:
            self.inbox.put_nowait(None)


async def test_unmodified_messages_are_forwarded_as_the_same_bytes_objects() -> None:
    messages = [b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}', b"\xff not json", b"[1,2]", b""]
    client = Pipe(messages)
    server = EchoServer()
    await RelaySession(Handlers()).run(client, server)
    assert server.written == messages
    assert all(sent is original for sent, original in zip(server.written, messages, strict=True))
    assert client.written == [b"echo:" + m for m in messages]
    assert server.write_closed


class ReplayStage:
    """Answers requests it has a recording for; forwards the rest."""

    def __init__(self, recorded: dict[bytes, bytes]) -> None:
        self.recorded = recorded

    async def handle(self, message: bytes, forward: MessageSink, reply: MessageSink) -> None:
        if message in self.recorded:
            await reply.write_message(self.recorded[message])
        else:
            await forward.write_message(message)


class Recorder(PassThrough):
    def __init__(self) -> None:
        self.seen: list[bytes] = []

    async def handle(self, message: bytes, forward: MessageSink, reply: MessageSink) -> None:
        self.seen.append(message)
        await super().handle(message, forward, reply)


async def test_stages_can_answer_forward_and_observe() -> None:
    client = Pipe([b"a", b"b", b"c"])
    server = EchoServer()
    recorder = Recorder()
    await RelaySession(Handlers(to_server=ReplayStage({b"b": b"recorded-b"}), to_client=recorder)).run(
        client, server
    )
    assert server.written == [b"a", b"c"]
    assert sorted(client.written) == sorted([b"echo:a", b"recorded-b", b"echo:c"])
    assert recorder.seen == [b"echo:a", b"echo:c"]


async def test_session_ends_when_the_server_stops_even_if_the_client_is_still_open() -> None:
    client = Pipe([b"x"], hang_at_end=True)
    server = Pipe([b"bye"])
    await asyncio.wait_for(RelaySession(Handlers()).run(client, server), 1.0)
    assert client.written == [b"bye"]
    assert not server.write_closed


async def test_a_server_that_ignores_end_of_stream_is_given_up_on() -> None:
    client = Pipe([b"x"])
    server = EchoServer(ignore_eof=True)
    await asyncio.wait_for(RelaySession(Handlers(), drain_timeout_s=0.05).run(client, server), 1.0)
    assert server.write_closed
    assert client.written == [b"echo:x"]


class Exploding:
    async def handle(self, message: bytes, forward: MessageSink, reply: MessageSink) -> None:
        raise RuntimeError("stage failed")


async def test_a_failing_stage_ends_the_session_with_its_error() -> None:
    client = Pipe([b"x"], hang_at_end=True)
    server = Pipe(hang_at_end=True)
    with pytest.raises(RuntimeError, match="stage failed"):
        await asyncio.wait_for(RelaySession(Handlers(to_server=Exploding())).run(client, server), 1.0)
    with pytest.raises(RuntimeError, match="stage failed"):
        await asyncio.wait_for(
            RelaySession(Handlers(to_client=Exploding())).run(Pipe(hang_at_end=True), Pipe([b"y"])), 1.0
        )


async def test_relay_sessions_builds_handlers_per_trajectory() -> None:
    seen: list[HubContext] = []

    class Coordinator:
        async def begin(self, channel: object, key: str) -> object:
            raise AssertionError

    def handlers(hub: HubContext) -> Handlers:
        seen.append(hub)
        return Handlers(to_server=ReplayStage({b"q": b"answer"}))

    hub = HubContext(info=INFO, coordinator=Coordinator())  # type: ignore[arg-type]
    session = relay_sessions(handlers, drain_timeout_s=0.05)(hub)
    client = Pipe([b"q"])
    await session.run(client, EchoServer())
    assert seen == [hub]
    assert client.written == [b"answer"]
