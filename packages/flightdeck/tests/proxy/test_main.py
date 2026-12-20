"""run_proxy end to end in process: a real child, real pipes, the real gateway app as hub."""

from __future__ import annotations

import contextlib
import os
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest

from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.proxy import (
    Handlers,
    HubContext,
    HubIncidents,
    MessageSink,
    ProxyOptions,
    ResourceLimits,
    StreamTransport,
    open_stdio,
    relay_sessions,
    run_proxy,
)
from flightdeck_core.types import Channel

TOKEN = "trajectory-token"
HUB = "http://127.0.0.1:8765"

ECHO = r"""
import sys
for line in sys.stdin.buffer:
    sys.stdout.buffer.write(line)
    sys.stdout.buffer.flush()
sys.exit(3)
"""
DEAF = "import time\nwhile True: time.sleep(1)\n"
STUBBORN = r"""
import signal, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
sys.stdout.write("ready\n")
sys.stdout.flush()
while True:
    time.sleep(1)
"""


@dataclass
class AgentPipes:
    """The agent's ends of the proxy's stdin and stdout."""

    to_proxy: int
    from_proxy: int
    proxy_stdin: int
    proxy_stdout: int

    async def open(self) -> StreamTransport:
        stdin = os.fdopen(self.proxy_stdin, "rb", buffering=0)
        stdout = os.fdopen(self.proxy_stdout, "wb", buffering=0)
        return await open_stdio(stdin, stdout)

    def send(self, *lines: bytes) -> None:
        os.write(self.to_proxy, b"".join(line + b"\n" for line in lines))

    def hang_up(self) -> None:
        os.close(self.to_proxy)

    def received(self) -> bytes:
        chunks = []
        while chunk := os.read(self.from_proxy, 65536):
            chunks.append(chunk)
        return b"".join(chunks)


@pytest.fixture
def agent() -> Iterator[AgentPipes]:
    stdin_r, stdin_w = os.pipe()
    stdout_r, stdout_w = os.pipe()
    pipes = AgentPipes(to_proxy=stdin_w, from_proxy=stdout_r, proxy_stdin=stdin_r, proxy_stdout=stdout_w)
    yield pipes
    for fd in (stdin_r, stdin_w, stdout_r, stdout_w):
        with contextlib.suppress(OSError):
            os.close(fd)


def options(
    agent: AgentPipes, hub_transport: httpx.AsyncBaseTransport, *command: str, **kwargs: Any
) -> ProxyOptions:
    return ProxyOptions(
        command=command or (sys.executable, "-c", ECHO),
        hub_url=HUB,
        token=kwargs.pop("token", TOKEN),
        hub_transport=hub_transport,
        stdio=agent.open,
        **kwargs,
    )


async def test_bytes_pass_through_unchanged_and_the_server_exit_code_is_returned(
    agent: AgentPipes, hub_transport: httpx.ASGITransport
) -> None:
    lines = [
        b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25"}}',
        b'{ "jsonrpc" : "2.0",  "method":"notifications/initialized" }',
        b"\xff\xfe not utf-8",
        b"not json at all",
        b"",
        b'{"id":2,"method":"tools/call","params":{"name":"x","arguments":{"b":1,"a":2}}}',
    ]
    agent.send(*lines)
    agent.hang_up()
    code = await run_proxy(options(agent, hub_transport))
    assert code == 3
    assert agent.received() == b"".join(line + b"\n" for line in lines)


async def test_stages_built_per_trajectory_use_the_hub_coordinator(
    agent: AgentPipes, hub_transport: httpx.ASGITransport, registry: Any
) -> None:
    joined: list[HubContext] = []

    class Stepper:
        def __init__(self, hub: HubContext) -> None:
            self.hub = hub

        async def handle(self, message: bytes, forward: MessageSink, reply: MessageSink) -> None:
            await self.hub.coordinator.begin(Channel.TOOL, message.decode())
            await forward.write_message(message)

    def handlers(hub: HubContext) -> Handlers:
        joined.append(hub)
        return Handlers(to_server=Stepper(hub))

    agent.send(b"k1", b"k2", b"k1")
    agent.hang_up()
    code = await run_proxy(options(agent, hub_transport, session_factory=relay_sessions(handlers)))
    assert code == 3
    assert agent.received() == b"k1\nk2\nk1\n"
    assert [hub.info.task for hub in joined] == ["refunds-02"]
    assert joined[0].info.spool_path == "spool/tool.jsonl"
    assert isinstance(joined[0].incidents, HubIncidents)
    assert registry.session.coordinator.calls == [
        (Channel.TOOL, "k1"),
        (Channel.TOOL, "k2"),
        (Channel.TOOL, "k1"),
    ]


async def test_unknown_token_fails_before_starting_the_server(
    agent: AgentPipes, hub_transport: httpx.ASGITransport, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    marker = tmp_path / "started"
    command = (sys.executable, "-c", f"open({str(marker)!r}, 'w')")
    code = await run_proxy(options(agent, hub_transport, *command, token="wrong"))
    assert code == ExitCode.ERROR
    assert not marker.exists()
    assert "HTTP 404" in caplog.text


async def test_missing_server_executable_is_an_error(
    agent: AgentPipes, hub_transport: httpx.ASGITransport, tmp_path: Path
) -> None:
    code = await run_proxy(options(agent, hub_transport, str(tmp_path / "absent")))
    assert code == ExitCode.ERROR


async def test_a_crashing_stage_stops_the_server_and_reports_an_error(
    agent: AgentPipes, hub_transport: httpx.ASGITransport, caplog: pytest.LogCaptureFixture
) -> None:
    class Crash:
        async def handle(self, message: bytes, forward: MessageSink, reply: MessageSink) -> None:
            raise RuntimeError("stage bug")

    agent.send(b"x")
    factory = relay_sessions(lambda hub: Handlers(to_server=Crash()))
    code = await run_proxy(options(agent, hub_transport, session_factory=factory, stop_timeout_s=2.0))
    assert code == ExitCode.ERROR
    assert "proxy crashed" in caplog.text
    assert "stage bug" in caplog.text


async def test_a_server_that_ignores_end_of_stream_is_terminated(
    agent: AgentPipes, hub_transport: httpx.ASGITransport
) -> None:
    agent.hang_up()
    factory = relay_sessions(lambda hub: Handlers(), drain_timeout_s=0.05)
    code = await run_proxy(
        options(agent, hub_transport, sys.executable, "-c", DEAF, session_factory=factory, stop_timeout_s=0.2)
    )
    assert code == 128 + 15


async def test_a_server_that_ignores_sigterm_is_killed(
    agent: AgentPipes, hub_transport: httpx.ASGITransport
) -> None:
    class HangUpWhenReady:
        """Hang up only once the server has ignored SIGTERM, so the test cannot race it."""

        async def handle(self, message: bytes, forward: MessageSink, reply: MessageSink) -> None:
            await forward.write_message(message)
            agent.hang_up()

    factory = relay_sessions(lambda hub: Handlers(to_client=HangUpWhenReady()), drain_timeout_s=0.05)
    code = await run_proxy(
        options(
            agent, hub_transport, sys.executable, "-c", STUBBORN, session_factory=factory, stop_timeout_s=0.3
        )
    )
    assert code == 128 + 9
    assert agent.received() == b"ready\n"


def test_defaults_scrub_the_real_environment_and_limit_resources() -> None:
    opts = ProxyOptions(command=("srv",), hub_url=HUB, token=TOKEN)
    assert opts.environ == dict(os.environ)
    assert opts.limits == ResourceLimits()
    assert opts.stdio is open_stdio
