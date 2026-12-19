"""Turn per-run timings into the PerfReport and the docs/PERF.md table."""

from __future__ import annotations

import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from flightdeck.contracts.results import PerfMetric, PerfReport
from flightdeck.report.encoding import round4
from flightdeck.report.perf_model import (
    NO_TARGET,
    P50_TARGET,
    P99_TARGET,
    STAGES,
    distribution,
    milliseconds,
    p50_met,
    p99_met,
)

CHANNELS: Final[dict[str, str]] = {
    "tool": "MCP stdio round trip, SDK client to SDK server",
    "model": "HTTP round trip, httpx to an OpenAI-compatible stub",
}


@dataclass(frozen=True, slots=True)
class RunStats:
    """One run's latency percentiles, in microseconds."""

    p50_us: float
    p99_us: float


@dataclass(frozen=True, slots=True)
class Measurements:
    floors: Mapping[str, Sequence[RunStats]]
    """Per channel ("tool", "model"), one entry per run."""
    through: Mapping[str, Sequence[RunStats]]
    """The same round trips through Flightdeck, for the channels registered."""
    stages: Mapping[str, Sequence[float]]
    """Per stage, the median microseconds of each run."""


def _floor_metrics(channel: str, runs: Sequence[RunStats]) -> list[PerfMetric]:
    label = CHANNELS[channel]
    return [
        PerfMetric(
            id=f"{channel}_floor_{name}",
            label=f"{label} (floor), {name}",
            value=distribution(values),
            target=NO_TARGET,
            met=None,
        )
        for name, values in (("p50", [r.p50_us for r in runs]), ("p99", [r.p99_us for r in runs]))
    ]


def _overhead_metrics(
    channel: str, floor: Sequence[RunStats], through: Sequence[RunStats]
) -> list[PerfMetric]:
    """Overhead per run is through-Flightdeck minus the floor measured in the same run."""
    p50 = [t.p50_us - f.p50_us for t, f in zip(through, floor, strict=True)]
    p99 = [t.p99_us - f.p99_us for t, f in zip(through, floor, strict=True)]
    p50_median, p99_median = statistics.median(p50), statistics.median(p99)
    floor_median = statistics.median([f.p50_us for f in floor])
    label = f"{CHANNELS[channel]}, overhead through Flightdeck"
    return [
        PerfMetric(
            id=f"{channel}_overhead_p50",
            label=f"{label}, p50",
            value=distribution(p50),
            target=P50_TARGET,
            met=p50_met(p50_median, floor_median),
        ),
        PerfMetric(
            id=f"{channel}_overhead_p99",
            label=f"{label}, p99",
            value=distribution(p99),
            target=P99_TARGET,
            met=p99_met(p99_median, p50_median),
        ),
    ]


def build_perf_report(
    measurements: Measurements, *, machine: str, commit: str, runs: int, command: str
) -> PerfReport:
    metrics: list[PerfMetric] = []
    for channel in CHANNELS:
        floor = measurements.floors.get(channel)
        if floor:
            metrics += _floor_metrics(channel, floor)
            through = measurements.through.get(channel)
            if through:
                metrics += _overhead_metrics(channel, floor, through)
    breakdown = {
        stage: round4(statistics.median(measurements.stages[stage]))
        for stage in STAGES
        if measurements.stages.get(stage)
    }
    return PerfReport(
        machine=machine,
        commit=commit,
        runs=runs,
        metrics=tuple(metrics),
        stage_breakdown_us=breakdown,
        command=command,
    )


def render_perf_table(report: PerfReport) -> str:
    """The block docs/PERF.md holds between its PERF markers."""
    met = {True: "yes", False: "no", None: "n/a"}
    lines = [
        f"Machine: {report.machine}. Commit: {report.commit}. Runs: {report.runs}.",
        f"Command: `{report.command}`.",
        "",
        "| Metric | Median | Min | Max | Target | Met |",
        "|---|---|---|---|---|---|",
    ]
    for metric in report.metrics:
        v = metric.value
        lines.append(
            f"| {metric.label} | {milliseconds(v.median)} | {milliseconds(v.minimum)} | "
            f"{milliseconds(v.maximum)} | {metric.target} | {met[metric.met]} |"
        )
    measured = {m.id.rsplit("_", 2)[0] for m in report.metrics if "_overhead_" in m.id}
    lines += [
        f"| {CHANNELS[c]}, overhead through Flightdeck | not run | | | {P50_TARGET} | |"
        for c in CHANNELS
        if c not in measured
    ]
    lines.append("")
    if report.stage_breakdown_us:
        lines += ["| Stage | Median per call |", "|---|---|"]
        lines += [f"| {stage} | {us:.2f} us |" for stage, us in report.stage_breakdown_us.items()]
    else:
        lines.append("Stage breakdown: not run (no stage probes are registered in report/perf_registry.py).")
    return "\n".join(lines) + "\n"
