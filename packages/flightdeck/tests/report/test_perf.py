"""Perf harness: timing with a fake clock, report assembly, the document block and the floors."""

from __future__ import annotations

import json
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import msgspec
import pytest
from mcp import Client

from flightdeck.contracts.results import PerfReport
from flightdeck.report import perf, perf_through
from flightdeck.report.errors import ReportError
from flightdeck.report.machine import cpu_model, describe_machine, memory, read_text
from flightdeck.report.perf import DOC_BEGIN, DOC_END, Harness, Plan, current_commit, parse_args, publish
from flightdeck.report.perf_model import STAGES, distribution, p50_met, p99_met, percentile
from flightdeck.report.perf_probes import HttpFloor, McpStdioFloor
from flightdeck.report.perf_registry import stage_probes, through_flightdeck_probes
from flightdeck.report.perf_report import Measurements, RunStats, build_perf_report, render_perf_table
from flightdeck.report.perf_servers import CHAT_BODY, CHAT_PATH, chat_app, mcp_server
from flightdeck.report.perf_servers import main as servers_main

ROOT = Path(__file__).resolve().parents[4]


class FakeTimer:
    """Each timed call takes ``durations[i]`` microseconds, in turn."""

    def __init__(self, durations_us: list[int]) -> None:
        self.now = 0
        self.durations = durations_us
        self.calls = 0
        self.started = False

    def __call__(self) -> int:
        if self.started:
            self.now += self.durations[self.calls % len(self.durations)] * 1000
            self.calls += 1
        self.started = not self.started
        return self.now


class CountingProbe:
    def __init__(self) -> None:
        self.sessions = 0
        self.trips = 0

    @asynccontextmanager
    async def session(self):
        self.sessions += 1

        async def trip() -> None:
            self.trips += 1

        yield trip


def test_percentile_and_distribution() -> None:
    samples = [float(v) for v in range(1, 101)]
    assert percentile(samples, 0.5) == 50.0
    assert percentile(samples, 0.99) == 99.0
    assert percentile([3.0], 0.99) == 3.0
    with pytest.raises(ValueError, match="no samples"):
        percentile([], 0.5)
    dist = distribution([3.0, 1.0, 2.123456])
    assert (dist.median, dist.minimum, dist.maximum, dist.unit) == (2.1235, 1.0, 3.0, "us")


def test_targets() -> None:
    assert p50_met(1000.0, 2000.0)
    assert not p50_met(1001.0, 2000.0)
    assert p50_met(1500.0, 20000.0)
    assert p99_met(3.0, 1.0)
    assert not p99_met(3.1, 1.0)
    assert not p99_met(1.0, -5.0)


async def test_harness_warms_up_then_times_each_round_trip() -> None:
    probe = CountingProbe()
    timer = FakeTimer(list(range(1, 101)))
    stats = await Harness(Plan(runs=1, warmup=7, iterations=100), timer).run_once(probe)
    assert (probe.sessions, probe.trips) == (1, 107)
    assert stats == RunStats(p50_us=50.0, p99_us=99.0)


async def test_collect_interleaves_floors_through_and_stages() -> None:
    floor, through, other = CountingProbe(), CountingProbe(), CountingProbe()
    calls: list[int] = []
    harness = Harness(Plan(runs=3, warmup=1, iterations=4), FakeTimer([10]))
    result = await harness.collect(
        {"tool": floor, "model": other},
        {"tool": through, "unknown": CountingProbe()},
        {"framing": lambda: calls.append(1)},
    )
    assert (floor.sessions, through.sessions, other.sessions) == (3, 3, 3)
    assert set(result.through) == {"tool"}
    assert len(result.floors["tool"]) == 3
    assert result.stages["framing"] == [10.0, 10.0, 10.0]
    assert len(calls) == 3 * 5


def _measurements(with_through: bool) -> Measurements:
    floor = [
        RunStats(p50_us=2000.0, p99_us=4000.0),
        RunStats(p50_us=2200.0, p99_us=4400.0),
        RunStats(p50_us=2100.0, p99_us=4100.0),
    ]
    through = [
        RunStats(p50_us=2500.0, p99_us=5000.0),
        RunStats(p50_us=2600.0, p99_us=6400.0),
        RunStats(p50_us=2400.0, p99_us=5100.0),
    ]
    return Measurements(
        floors={"tool": floor, "model": floor},
        through={"tool": through} if with_through else {},
        stages={"forward": [3.0, 1.0, 2.0], "framing": [0.5, 0.25, 0.75]} if with_through else {},
    )


def test_report_with_overhead_and_stage_breakdown() -> None:
    report = build_perf_report(_measurements(True), machine="m", commit="c", runs=3, command="cmd")
    ids = [metric.id for metric in report.metrics]
    assert ids == [
        "tool_floor_p50",
        "tool_floor_p99",
        "tool_overhead_p50",
        "tool_overhead_p99",
        "model_floor_p50",
        "model_floor_p99",
    ]
    metrics = {metric.id: metric for metric in report.metrics}
    assert metrics["tool_floor_p50"].met is None
    overhead = metrics["tool_overhead_p50"]
    assert (overhead.value.median, overhead.value.minimum, overhead.value.maximum) == (400.0, 300.0, 500.0)
    assert overhead.met is True
    p99 = metrics["tool_overhead_p99"]
    assert (p99.value.median, p99.met) == (1000.0, True)
    assert list(report.stage_breakdown_us) == ["framing", "forward"]
    assert report.stage_breakdown_us == {"framing": 0.5, "forward": 2.0}
    table = render_perf_table(report)
    assert (
        "| MCP stdio round trip, SDK client to SDK server, overhead through Flightdeck, p50 | 0.400 ms |"
        in table
    )
    assert (
        "| HTTP round trip, httpx to an OpenAI-compatible stub, overhead through Flightdeck | not run |"
        in table
    )
    assert "| framing | 0.50 us |" in table


def test_report_with_floors_only() -> None:
    report = build_perf_report(_measurements(False), machine="m", commit="c", runs=3, command="cmd")
    assert [m.id for m in report.metrics] == [
        "tool_floor_p50",
        "tool_floor_p99",
        "model_floor_p50",
        "model_floor_p99",
    ]
    table = render_perf_table(report)
    assert table.count("| not run |") == 2
    assert "Stage breakdown: not run" in table
    assert (
        "| MCP stdio round trip, SDK client to SDK server (floor), p50 | 2.100 ms | 2.000 ms | 2.200 ms |"
        in table
    )


def test_every_channel_and_stage_has_a_probe() -> None:
    assert set(through_flightdeck_probes(sys.executable)) == {"tool", "model"}
    assert tuple(stage_probes()) == STAGES


async def test_each_stage_probe_runs_its_stage() -> None:
    harness = Harness(Plan(runs=1, warmup=1, iterations=3), time.perf_counter_ns)
    for name, probe in stage_probes().items():
        assert await harness.stage_once(probe) >= 0, name


def test_the_perf_project_names_the_stub_and_a_salt_outside_it(tmp_path: Path) -> None:
    config = perf_through.make_project(tmp_path, 4321)
    text = config.read_text()
    assert 'base_url = "http://127.0.0.1:4321/v1"' in text
    assert f'salt_file = "{tmp_path / "salt"}"' in text
    assert (config.parent / "faultplans" / "clean.toml").is_file()


async def test_a_gateway_that_prints_no_document_is_a_report_error() -> None:
    async with perf_through._process(sys.executable, "-c", "print('not json')") as process:
        with pytest.raises(ReportError, match="start-up document"):
            await perf_through._document(process)


@pytest.mark.slow
async def test_round_trips_through_flightdeck_reach_the_floor_servers() -> None:
    for channel, probe in through_flightdeck_probes(sys.executable).items():
        async with probe.session() as round_trip:
            assert await round_trip() is not None, channel
            await round_trip()


def test_machine_description() -> None:
    cpuinfo = "processor : 0\nmodel name\t: Example CPU 9000\nflags : x\n"
    assert cpu_model(cpuinfo) == "Example CPU 9000"
    assert cpu_model(None)
    assert memory("MemTotal:       16384000 kB\n") == "15.6 GiB memory"
    assert memory("MemTotal: lots\n") == "unknown memory"
    assert memory(None) == "unknown memory"
    text = describe_machine({"/proc/cpuinfo": cpuinfo, "/proc/meminfo": "MemTotal: 1048576 kB"}.get)
    assert text.startswith("Example CPU 9000, ")
    assert "logical CPUs, 1.0 GiB memory, " in text
    assert read_text("/nonexistent/flightdeck") is None


def test_commit(tmp_path) -> None:
    assert current_commit(tmp_path) == "unknown"
    commit = current_commit(ROOT)
    assert len(commit.removesuffix("-dirty")) == 12


def test_parse_args() -> None:
    args = parse_args(["--runs", "5", "--out", "results/perf.json"])
    assert (args.runs, args.out, args.smoke, args.doc) == (
        5,
        Path("results/perf.json"),
        False,
        Path("docs/PERF.md"),
    )
    assert parse_args(["--smoke"]).smoke
    with pytest.raises(SystemExit):
        parse_args([])
    with pytest.raises(SystemExit):
        parse_args(["--smoke", "--runs", "0"])


def _report() -> PerfReport:
    return build_perf_report(_measurements(True), machine="m", commit="c", runs=3, command="cmd")


def test_publish_writes_json_and_rewrites_the_document(tmp_path) -> None:
    doc = tmp_path / "PERF.md"
    doc.write_text(f"# Perf\n\n{DOC_BEGIN}\nold\n{DOC_END}\n")
    out = tmp_path / "results" / "perf.json"
    publish(_report(), out, doc)
    assert msgspec.json.decode(out.read_bytes(), type=PerfReport) == _report()
    assert out.read_text().endswith("}\n")
    assert "| framing | 0.50 us |" in doc.read_text()
    assert "old" not in doc.read_text()


def test_publish_without_markers_still_writes_results(tmp_path, capsys) -> None:
    out = tmp_path / "perf.json"
    publish(_report(), out, tmp_path / "missing.md")
    assert out.exists()
    assert "the document was not updated" in capsys.readouterr().err


def test_main_writes_and_prints(tmp_path, monkeypatch, capsys) -> None:
    seen = {}

    def fake_measure(plan, timer, command):
        seen.update(plan=plan, command=command)
        return _report()

    monkeypatch.setattr(perf, "measure", fake_measure)
    out = tmp_path / "perf.json"
    assert (
        perf.main(
            [
                "--runs",
                "2",
                "--warmup",
                "3",
                "--iterations",
                "4",
                "--out",
                str(out),
                "--doc",
                str(tmp_path / "x.md"),
            ]
        )
        == 0
    )
    assert seen["plan"] == Plan(runs=2, warmup=3, iterations=4)
    assert seen["command"] == f"python -m flightdeck.report.perf --runs 2 --out {out.as_posix()}"
    assert json.loads(out.read_text())["runs"] == 3
    assert "| Metric |" in capsys.readouterr().out
    assert perf.main(["--smoke"]) == 0
    assert seen["plan"] == perf.SMOKE


async def test_chat_stub_answers_with_a_fixed_completion() -> None:
    transport = httpx.ASGITransport(app=chat_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://perf") as client:
        response = await client.post(CHAT_PATH, content=b"{}")
    assert response.status_code == 200
    assert response.content == CHAT_BODY
    assert json.loads(CHAT_BODY)["choices"][0]["message"]["content"] == "ok"


async def test_mcp_echo_server_in_process() -> None:
    async with Client(mcp_server()) as client:
        result = await client.call_tool("echo", {"text": "ping"})
    assert result.structured_content == {"result": "ping"}


def test_servers_usage_error(capsys) -> None:
    assert servers_main(["nope"]) == 64
    assert "usage" in capsys.readouterr().err


@pytest.mark.slow
async def test_real_floors_measure_round_trips() -> None:
    harness = Harness(Plan(runs=1, warmup=2, iterations=10), time.perf_counter_ns)
    for probe in (McpStdioFloor(sys.executable), HttpFloor(sys.executable)):
        stats = await harness.run_once(probe)
        assert 0 < stats.p50_us <= stats.p99_us
