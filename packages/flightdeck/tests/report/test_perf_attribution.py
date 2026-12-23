"""Attribution of the overhead: the tracing launcher, span accounting, replay throughput."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from flightdeck.report import perf_replay, perf_trace
from flightdeck.report.errors import ReportError
from flightdeck.report.perf import Harness, Plan
from flightdeck.report.perf_attribution import channel_parts, exclusive_times, parts_of, relay_parts
from flightdeck.report.perf_model import PARTS, REPLAY_STAGES
from flightdeck.report.perf_probes import Probe
from flightdeck.report.perf_registry import parts_probes
from flightdeck.report.perf_replay import replay_times, sample
from flightdeck.report.perf_report import Measurements, RunStats, build_perf_report, render_perf_table
from flightdeck.report.perf_through import Launch, checkout
from flightdeck.report.perf_trace import SPANS, Recorder, Span, install, read_spans


def test_nested_spans_are_counted_once_and_the_gaps_between_are_the_loop() -> None:
    spans: list[Span] = [
        ("framing", 10, 12),
        ("ticket", 15, 40),
        ("hub", 20, 30),
        ("server", 41, 80),
        ("write", 42, 45),
        ("write", 85, 120),
    ]
    times = exclusive_times((0, 100), spans)
    # The last write outlives the client's call and is cut at its end.
    assert times == {"framing": 2, "loop": 3 + 1 + 5, "ticket": 15, "hub": 10, "server": 36, "write": 3 + 15}
    assert sum(times.values()) == 100 - 10
    assert exclusive_times((0, 100), []) == {}


def test_parts_are_medians_over_calls_of_the_spans_inside_each_call() -> None:
    windows = [(0, 10_000), (20_000, 30_000), (40_000, 50_000)]
    spans: list[Span] = [
        ("ticket", 41_000, 45_000),
        ("ticket", 1_000, 3_000),
        ("spool", 21_000, 22_000),
        ("ticket", 23_000, 26_000),
        ("ticket", 12_000, 19_000),
    ]
    parts = parts_of("tool", windows, spans)
    assert parts["ticket"] == 3.0
    assert parts["spool"] == 0.0
    assert set(parts) == set(PARTS["tool"]) - {"relay_hop"}


def test_every_published_part_has_a_span() -> None:
    names = {part for parts in PARTS.values() for part in parts} | set(REPLAY_STAGES)
    assert names - {"loop", "relay_hop"} <= set(SPANS)


async def test_a_recorder_times_calls_and_keeps_results_and_errors(tmp_path: Path) -> None:
    ticks = iter(range(0, 1000, 10))
    recorder = Recorder(lambda: next(ticks))

    async def double(value: int) -> int:
        return 2 * value

    def fail() -> None:
        raise ValueError("kept")

    assert await recorder.wrap("async", double)(4) == 8  # type: ignore[misc]
    with pytest.raises(ValueError, match="kept"):
        recorder.wrap("sync", fail)()
    assert recorder.spans == [("async", 0, 10), ("sync", 20, 30)]
    recorder.write(tmp_path / "spans")
    assert read_spans(tmp_path / "spans") == recorder.spans


def test_install_replaces_the_named_functions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(json, "dumps", json.dumps)
    monkeypatch.setattr(json.JSONEncoder, "encode", json.JSONEncoder.encode)
    recorder = Recorder(lambda: 0)
    install(recorder, {"dumps": ["json:dumps"], "encode": ["json:JSONEncoder.encode"]})
    assert json.dumps([1]) == "[1]"
    assert [name for name, _, _ in recorder.spans] == ["encode", "dumps"]


def test_every_span_target_exists_and_the_cli_still_runs(tmp_path: Path) -> None:
    out = tmp_path / "spans"
    done = subprocess.run(
        [sys.executable, "-m", perf_trace.__name__, str(out), "--help"], capture_output=True, check=False
    )
    assert done.returncode == 0, done.stderr
    assert b"flightdeck" in done.stdout
    assert read_spans(out) == []


async def test_channel_parts_reads_the_span_files_of_every_process() -> None:
    class Wrote:
        def __init__(self, launch: Launch) -> None:
            self.files = [Path(launch(role)[-1]) for role in ("gateway", "proxy")]

        @asynccontextmanager
        async def session(self) -> AsyncIterator[Any]:
            yield None
            self.files[0].write_text('["hub",2000,3000]\n')
            self.files[1].write_text('["ticket",1000,5000]\n')

    async def windows(probe: Probe) -> Sequence[tuple[int, int]]:
        async with probe.session():
            return [(0, 9000)]

    parts = await channel_parts("tool", Wrote, windows)
    assert (parts["tool.ticket"], parts["tool.hub"], parts["tool.loop"]) == (3.0, 1.0, 0.0)


async def test_the_relay_hop_is_the_relay_minus_the_floor_beside_it() -> None:
    durations = iter([2_000_000, 2_600_000])

    async def windows(probe: Probe) -> Sequence[tuple[int, int]]:
        return [(0, next(durations))]

    assert await relay_parts(sys.executable, windows) == {"tool.relay_hop": 600.0}


def test_replay_times_are_per_trajectory_and_add_up() -> None:
    spans: list[Span] = [
        ("trajectory", 1_000_000, 5_000_000),
        ("trajectory", 2_000_000, 9_000_000),
        ("seed_state", 1_000_000, 4_000_000),
        ("lookup", 4_000_000, 5_000_000),
        ("quota", 0, 9_000_000),
    ]
    times = replay_times(spans, 2)
    assert times["replay.trajectory"] == 4000.0
    assert (times["replay.seed_state"], times["replay.lookup"], times["replay.other"]) == (
        1500.0,
        500.0,
        2000.0,
    )
    with pytest.raises(ReportError, match="2 trajectories were traced, 3 were replayed"):
        replay_times(spans, 3)


def test_the_replay_sample_is_every_task_under_the_gate_plans(tmp_path: Path) -> None:
    folders = sample(checkout())
    assert len(folders) == 48
    assert {folder.parent.name for folder in folders} == {"clean", "mixed-30"}
    with pytest.raises(ReportError, match="no cassettes to replay"):
        perf_replay._copy_sample(tmp_path, tmp_path / "project")


def _report(stages: dict[str, list[float]]) -> Any:
    floor, through = [RunStats(2000.0, 4000.0)] * 2, [RunStats(3500.0, 6000.0)] * 2
    measured = Measurements(floors={"tool": floor}, through={"tool": through}, stages=stages)
    return build_perf_report(measured, machine="m", commit="c", runs=2, command="cmd")


def test_the_parts_of_a_channel_add_up_to_its_published_overhead() -> None:
    report = _report({"tool.ticket": [500.0, 700.0], "tool.relay_hop": [400.0, 400.0], "framing": [2.0, 2.0]})
    assert report.stage_breakdown_us == {
        "framing": 2.0,
        "tool.ticket": 600.0,
        "tool.relay_hop": 400.0,
        "tool.unattributed": 500.0,
    }
    table = render_perf_table(report)
    assert "| framing | 2.00 us |" in table
    assert "| ticket | 600 us | 40% |" in table
    assert "| unattributed | 500 us | 33% |" in table


def test_replay_throughput_is_published_as_a_rate() -> None:
    report = _report({"replay.trajectory": [100_000.0, 200_000.0], "replay.seed_state": [90_000.0, 90_000.0]})
    [metric] = [m for m in report.metrics if m.id == "replay_throughput"]
    assert (metric.value.minimum, metric.value.median, metric.value.maximum) == (5.0, 7.5, 10.0)
    assert metric.value.unit == "trajectories/s"
    assert "replay.trajectory" not in report.stage_breakdown_us
    table = render_perf_table(report)
    assert "| 7.5 trajectories/s | 5.0 trajectories/s | 10.0 trajectories/s | none | n/a |" in table
    assert "| seed_state | 90000 us | 100% |" in table


@pytest.mark.slow
async def test_real_processes_yield_every_part() -> None:
    harness = Harness(Plan(runs=1, warmup=2, iterations=5), asyncio_timer)
    probes = parts_probes(sys.executable)
    tool = await probes["tool"](harness.windows)
    assert all(tool[f"tool.{part}"] > 0 for part in ("ticket", "hub", "spool", "redaction", "loop"))
    model = await probes["model"](harness.windows)
    assert all(model[f"model.{part}"] > 0 for part in ("handler", "quota", "upstream"))
    assert set(await probes["relay"](harness.windows)) == {"tool.relay_hop"}


@pytest.mark.slow
async def test_the_sample_replays_strictly() -> None:
    times = await parts_probes(sys.executable)["replay"](Harness(Plan(), asyncio_timer).windows)
    assert times["replay.trajectory"] > times["replay.seed_state"] > 0
    assert times["replay.lookup"] > 0


def asyncio_timer() -> int:
    """The monotonic clock the traced processes also read."""
    return int(asyncio.get_running_loop().time() * 1e9)
