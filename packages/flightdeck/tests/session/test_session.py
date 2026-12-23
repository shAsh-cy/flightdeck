"""Trajectory session: one step order across channels, keys over redacted requests."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from flightdeck.canonical.clock import VirtualClock
from flightdeck.cassette import key_for
from flightdeck.cassette.spool import read_spool
from flightdeck.contracts.errors import CassetteError
from flightdeck.contracts.ports import StepDraft, StepTicket
from flightdeck.session import FileDraftSpool, LocalCoordinator, SessionWiringError, TrajectorySession
from flightdeck_core.types import (
    EMPTY_LABELS,
    Channel,
    Context,
    ContextFactory,
    Direction,
    Era,
    Frame,
    FrameKind,
)


def frame(channel: Channel, body: bytes, kind: FrameKind = FrameKind.REQUEST) -> Frame:
    return Frame(channel=channel, direction=Direction.TO_UPSTREAM, kind=kind, body=body, method="m")


class RecordingExchanger:
    """An Exchanger that 'redacts' by uppercasing and returns the context it got."""

    def __init__(self) -> None:
        self.contexts: list[Context] = []
        self.redacted: list[Frame] = []

    async def exchange(self, request: Frame, context_for: ContextFactory) -> Frame | None:
        redacted = Frame(
            channel=request.channel,
            direction=request.direction,
            kind=request.kind,
            body=request.body.upper(),
            method=request.method,
        )
        self.redacted.append(redacted)
        self.contexts.append(await context_for(redacted))
        if request.kind is not FrameKind.REQUEST:
            return None
        return Frame(
            channel=request.channel, direction=Direction.TO_CLIENT, kind=FrameKind.RESPONSE, body=b"{}"
        )


async def test_coordinator_counts_steps_across_channels_and_occurrences_per_key() -> None:
    clock = VirtualClock()
    coordinator = LocalCoordinator(clock)
    first = await coordinator.begin(Channel.MODEL, "k")
    clock.advance(25)
    second = await coordinator.begin(Channel.TOOL, "k")
    third = await coordinator.begin(Channel.MODEL, "k")
    fourth = await coordinator.begin(Channel.MODEL, "other")
    assert [first, second, third, fourth] == [
        StepTicket(step=0, occurrence=0, vt_ms=0),
        StepTicket(step=1, occurrence=0, vt_ms=25),
        StepTicket(step=2, occurrence=1, vt_ms=25),
        StepTicket(step=3, occurrence=0, vt_ms=25),
    ]


async def test_concurrent_exchanges_get_distinct_steps_in_arrival_order() -> None:
    coordinator = LocalCoordinator(VirtualClock())
    tickets = await asyncio.gather(*(coordinator.begin(Channel.TOOL, "same") for _ in range(20)))
    assert [t.step for t in tickets] == list(range(20))
    assert [t.occurrence for t in tickets] == list(range(20))


async def test_session_builds_the_context_from_the_redacted_request() -> None:
    clock = VirtualClock(start_ms=500)
    tool, model = RecordingExchanger(), RecordingExchanger()
    session = TrajectorySession(
        "run-1", "t01", 3, LocalCoordinator(clock), {Channel.TOOL: tool, Channel.MODEL: model}
    )
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"q": "x"}}).encode()
    response = await session.exchange(Channel.TOOL, Era.MCP_2026_07_28, frame(Channel.TOOL, body))
    await session.exchange(Channel.MODEL, Era.OPENAI_CHAT, frame(Channel.MODEL, b'{"model":"m"}'))
    await session.exchange(Channel.TOOL, Era.MCP_2026_07_28, frame(Channel.TOOL, body))
    assert response is not None
    first, again = tool.contexts
    [chat] = model.contexts
    assert first == Context(
        channel=Channel.TOOL,
        era=Era.MCP_2026_07_28,
        run_id="run-1",
        task_id="t01",
        trial_index=3,
        step_index=0,
        virtual_time_ms=500,
        request_key=key_for(Channel.TOOL, tool.redacted[0]),
        occurrence=0,
    )
    assert first.request_key != key_for(Channel.TOOL, frame(Channel.TOOL, body))
    assert first.labels is EMPTY_LABELS
    assert (chat.step_index, chat.era, chat.occurrence) == (1, Era.OPENAI_CHAT, 0)
    assert (again.step_index, again.request_key, again.occurrence) == (2, first.request_key, 1)


async def test_notifications_are_keyed_and_unknown_frames_are_not() -> None:
    exchanger = RecordingExchanger()
    session = TrajectorySession("r", "t", 0, LocalCoordinator(VirtualClock()), {Channel.TOOL: exchanger})
    note = frame(
        Channel.TOOL, b'{"jsonrpc":"2.0","method":"notifications/initialized"}', FrameKind.NOTIFICATION
    )
    assert await session.exchange(Channel.TOOL, Era.MCP_2025_11_25, note) is None
    await session.exchange(
        Channel.TOOL, Era.MCP_2025_11_25, frame(Channel.TOOL, b"garbage", FrameKind.UNKNOWN)
    )
    await session.exchange(Channel.TOOL, Era.MCP_2025_11_25, frame(Channel.TOOL, b"other", FrameKind.UNKNOWN))
    keyed, unknown, unknown_again = exchanger.contexts
    assert keyed.request_key == key_for(Channel.TOOL, exchanger.redacted[0])
    assert (unknown.request_key, unknown.occurrence) == ("", 0)
    assert (unknown_again.request_key, unknown_again.occurrence) == ("", 1)


async def test_unwired_channel_and_mismatched_frame_are_refused() -> None:
    session = TrajectorySession(
        "r", "t", 0, LocalCoordinator(VirtualClock()), {Channel.TOOL: RecordingExchanger()}
    )
    with pytest.raises(SessionWiringError, match="no pipeline"):
        await session.exchange(Channel.MODEL, Era.OPENAI_CHAT, frame(Channel.MODEL, b"{}"))
    with pytest.raises(SessionWiringError, match="model frame"):
        await session.exchange(Channel.TOOL, Era.MCP_2025_11_25, frame(Channel.MODEL, b"{}"))


def _draft(step: int) -> StepDraft:
    request = frame(Channel.TOOL, b'{"jsonrpc":"2.0","id":%d,"method":"x"}' % step)
    return StepDraft(
        step=step,
        channel=Channel.TOOL,
        era=Era.MCP_2025_11_25,
        key=key_for(Channel.TOOL, request),
        occurrence=0,
        vt_ms=step,
        request=request,
        response=Frame(
            channel=Channel.TOOL, direction=Direction.TO_CLIENT, kind=FrameKind.RESPONSE, body=b"\xff"
        ),
    )


def test_file_spool_appends_lines_the_writer_can_read(tmp_path: Path) -> None:
    spool = FileDraftSpool(tmp_path / "proxy.spool")
    drafts = [_draft(3), _draft(1)]
    for item in drafts:
        spool.append(item)
    assert spool.path == tmp_path / "proxy.spool"
    assert read_spool(spool.path) == drafts
    assert stat.S_IMODE(spool.path.stat().st_mode) == 0o600
    assert spool.path.read_bytes().count(b"\n") == 2


def test_two_spool_handles_on_one_file_interleave_whole_lines(tmp_path: Path) -> None:
    path = tmp_path / "shared.spool"
    first, second = FileDraftSpool(path), FileDraftSpool(path)
    for step in range(10):
        (first if step % 2 else second).append(_draft(step))
    assert [d.step for d in read_spool(path)] == list(range(10))


def test_a_spool_is_synced_once_when_it_is_read_not_per_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    synced: list[int] = []
    monkeypatch.setattr(os, "fsync", lambda fd: synced.append(os.fstat(fd).st_ino))
    path = tmp_path / "proxy.spool"
    for step in range(5):
        FileDraftSpool(path).append(_draft(step))
    assert synced == []
    assert len(read_spool(path)) == 5
    assert synced == [path.stat().st_ino]


APPEND_THEN_DIE = """
import os, signal, sys
from pathlib import Path
from flightdeck.cassette.spool import read_spool
from flightdeck.session import FileDraftSpool
source, target = map(Path, sys.argv[1:])
for draft in read_spool(source):
    FileDraftSpool(target).append(draft)
os.kill(os.getpid(), signal.SIGKILL)
"""


def test_steps_appended_by_a_process_that_is_killed_are_all_read(tmp_path: Path) -> None:
    source, target = tmp_path / "source.spool", tmp_path / "proxy.spool"
    drafts = [_draft(step) for step in range(20)]
    for item in drafts:
        FileDraftSpool(source).append(item)
    died = subprocess.run([sys.executable, "-c", APPEND_THEN_DIE, source, target], check=False)
    assert died.returncode == -signal.SIGKILL
    assert read_spool(target) == drafts


def test_short_write_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_write = os.write
    monkeypatch.setattr(os, "write", lambda fd, data: real_write(fd, data[:5]))
    with pytest.raises(CassetteError, match="short write"):
        FileDraftSpool(tmp_path / "s").append(_draft(0))


async def test_session_exposes_its_coordinator_for_the_gateway_hub() -> None:
    # The gateway's /hub/{token}/begin route hands out tickets through
    # session.coordinator; without it a process-mode proxy cannot join.
    coordinator = LocalCoordinator(VirtualClock())
    session = TrajectorySession("run", "task", 0, coordinator, {})
    assert session.coordinator is coordinator
    ticket = await session.coordinator.begin(Channel.TOOL, "k")
    assert ticket == StepTicket(step=0, occurrence=0, vt_ms=0)
