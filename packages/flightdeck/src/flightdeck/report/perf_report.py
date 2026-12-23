"""Turn per-run timings into the PerfReport and the docs/PERF.md table."""

from __future__ import annotations

import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from flightdeck.contracts.results import Distribution, PerfMetric, PerfReport
from flightdeck.report.encoding import round4
from flightdeck.report.perf_model import (
    NO_REPLAY_TARGET,
    NO_TARGET,
    OTHER,
    P50_TARGET,
    P99_TARGET,
    PARTS,
    RATE_UNIT,
    REPLAY,
    REPLAY_STAGES,
    REPLAY_THROUGHPUT,
    STAGES,
    TRAJECTORY,
    UNATTRIBUTED,
    distribution,
    milliseconds,
    p50_met,
    p99_met,
    part_id,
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
    """Per stage or named part, the median microseconds of each run."""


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


def _replay_metrics(per_trajectory_us: Sequence[float]) -> list[PerfMetric]:
    if not per_trajectory_us:
        return []
    return [
        PerfMetric(
            id=REPLAY_THROUGHPUT,
            label="Strict replay of whole trajectories, one process",
            value=distribution([1e6 / us for us in per_trajectory_us], RATE_UNIT),
            target=NO_REPLAY_TARGET,
            met=None,
        )
    ]


def _breakdown(stages: Mapping[str, Sequence[float]], metrics: Sequence[PerfMetric]) -> dict[str, float]:
    """The published median of every stage and part. A channel's parts, with what they
    leave ``unattributed``, add up to its p50 overhead in the same report."""

    def medians(names: Sequence[str]) -> dict[str, float]:
        return {name: round4(statistics.median(stages[name])) for name in names if stages.get(name)}

    breakdown = medians(STAGES)
    overheads = {metric.id: metric.value.median for metric in metrics}
    for channel, parts in PARTS.items():
        attributed = medians([part_id(channel, part) for part in parts])
        overhead = overheads.get(f"{channel}_overhead_p50")
        if attributed and overhead is not None:
            rest = round4(overhead - sum(attributed.values()))
            breakdown |= attributed | {part_id(channel, UNATTRIBUTED): rest}
    return breakdown | medians([part_id(REPLAY, stage) for stage in (*REPLAY_STAGES, OTHER)])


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
    metrics += _replay_metrics(measurements.stages.get(part_id(REPLAY, TRAJECTORY), ()))
    return PerfReport(
        machine=machine,
        commit=commit,
        runs=runs,
        metrics=tuple(metrics),
        stage_breakdown_us=_breakdown(measurements.stages, metrics),
        command=command,
    )


def _amount(value: float, unit: str) -> str:
    return f"{value:.1f} {unit}" if unit == RATE_UNIT else milliseconds(value)


def _metric_row(metric: PerfMetric) -> str:
    met = {True: "yes", False: "no", None: "n/a"}[metric.met]
    v: Distribution = metric.value
    amounts = " | ".join(_amount(value, v.unit) for value in (v.median, v.minimum, v.maximum))
    return f"| {metric.label} | {amounts} | {metric.target} | {met} |"


def _group_table(report: PerfReport, group: str, title: str) -> list[str]:
    """The parts of one channel, or of replay, with their share of the group's total."""
    prefix = part_id(group, "")
    parts = {k.removeprefix(prefix): v for k, v in report.stage_breakdown_us.items() if k.startswith(prefix)}
    total = sum(parts.values())
    if total <= 0:
        return []
    rows = [f"| {name} | {us:.0f} us | {100 * us / total:.0f}% |" for name, us in parts.items()]
    return ["", f"| {title} | Median | Share |", "|---|---|---|", *rows]


def _stage_table(report: PerfReport) -> list[str]:
    stages = {name: us for name, us in report.stage_breakdown_us.items() if name in STAGES}
    if not stages:
        return ["Stage breakdown: not run (no stage probes are registered in report/perf_registry.py)."]
    rows = [f"| {stage} | {us:.2f} us |" for stage, us in stages.items()]
    return ["| Stage | Median per call |", "|---|---|", *rows]


def render_perf_table(report: PerfReport) -> str:
    """The block docs/PERF.md holds between its PERF markers."""
    lines = [
        f"Machine: {report.machine}. Commit: {report.commit}. Runs: {report.runs}.",
        f"Command: `{report.command}`.",
        "",
        "| Metric | Median | Min | Max | Target | Met |",
        "|---|---|---|---|---|---|",
        *(_metric_row(metric) for metric in report.metrics),
    ]
    measured = {m.id.rsplit("_", 2)[0] for m in report.metrics if "_overhead_" in m.id}
    lines += [
        f"| {CHANNELS[c]}, overhead through Flightdeck | not run | | | {P50_TARGET} | |"
        for c in CHANNELS
        if c not in measured
    ]
    lines += ["", *_stage_table(report)]
    lines += _group_table(report, "tool", "Part of the tool channel's p50 overhead")
    lines += _group_table(report, "model", "Part of the model channel's p50 overhead")
    lines += _group_table(report, REPLAY, "Part of one trajectory's strict replay")
    return "\n".join(lines) + "\n"
