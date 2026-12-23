"""Perf harness (docs/EXPERIMENTS.md E5, docs/PERF.md).

    python -m flightdeck.report.perf --runs N --out results/perf.json [--smoke]

Each run opens a fresh session per probe (a new server subprocess), sends
``warmup`` untimed round trips, then times ``iterations`` round trips and keeps
their p50 and p99. Across runs the report gives the median with the minimum and
maximum. ``--smoke`` does one short run and writes nothing.

The monotonic timer is injected: this module is the process boundary that
binds it to ``time.perf_counter_ns``; tests pass a fake one.
"""

from __future__ import annotations

import argparse
import asyncio
import inspect
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from flightdeck.contracts.results import PerfReport
from flightdeck.report.encoding import write_json
from flightdeck.report.errors import MarkerError
from flightdeck.report.machine import describe_machine
from flightdeck.report.markers import update_file
from flightdeck.report.perf_model import percentile
from flightdeck.report.perf_probes import HttpFloor, McpStdioFloor, Probe, StageProbe
from flightdeck.report.perf_registry import (
    PartsProbe,
    parts_probes,
    stage_probes,
    through_flightdeck_probes,
)
from flightdeck.report.perf_report import Measurements, RunStats, build_perf_report, render_perf_table

type Timer = Callable[[], int]
"""Monotonic nanoseconds."""

DOC_BEGIN: Final[str] = "<!-- PERF:BEGIN -->"
DOC_END: Final[str] = "<!-- PERF:END -->"
NS_PER_US: Final[float] = 1000.0


@dataclass(frozen=True, slots=True)
class Plan:
    runs: int = 5
    warmup: int = 200
    iterations: int = 2000


DEFAULT: Final[Plan] = Plan()
SMOKE: Final[Plan] = Plan(runs=1, warmup=10, iterations=50)


class Harness:
    def __init__(self, plan: Plan, timer: Timer) -> None:
        self._plan = plan
        self._timer = timer

    async def windows(self, probe: Probe) -> list[tuple[int, int]]:
        """Start and end of every timed round trip of one fresh session."""
        async with probe.session() as round_trip:
            for _ in range(self._plan.warmup):
                await round_trip()
            timed = []
            for _ in range(self._plan.iterations):
                start = self._timer()
                await round_trip()
                timed.append((start, self._timer()))
        return timed

    async def run_once(self, probe: Probe) -> RunStats:
        samples = [(end - start) / NS_PER_US for start, end in await self.windows(probe)]
        return RunStats(p50_us=percentile(samples, 0.50), p99_us=percentile(samples, 0.99))

    async def stage_once(self, stage: StageProbe) -> float:
        """Median microseconds per call of one stage in one run. A stage that is a
        coroutine in the pipeline returns an awaitable, which is awaited inside the timing."""
        for _ in range(self._plan.warmup):
            await _settled(stage())
        samples = []
        for _ in range(self._plan.iterations):
            start = self._timer()
            await _settled(stage())
            samples.append((self._timer() - start) / NS_PER_US)
        return statistics.median(samples)

    async def collect(
        self,
        floors: Mapping[str, Probe],
        through: Mapping[str, Probe],
        stages: Mapping[str, StageProbe],
        parts: Mapping[str, PartsProbe] | None = None,
    ) -> Measurements:
        """Runs interleave floor and through-Flightdeck probes, so each overhead is taken
        against a floor measured under the same machine conditions."""
        floor_runs: dict[str, list[RunStats]] = {channel: [] for channel in floors}
        through_runs: dict[str, list[RunStats]] = {channel: [] for channel in through if channel in floors}
        stage_runs: dict[str, list[float]] = defaultdict(list)
        for _ in range(self._plan.runs):
            for channel, probe in floors.items():
                floor_runs[channel].append(await self.run_once(probe))
                if channel in through_runs:
                    through_runs[channel].append(await self.run_once(through[channel]))
            for name, stage in stages.items():
                stage_runs[name].append(await self.stage_once(stage))
            for measure_parts in (parts or {}).values():
                for name, value in (await measure_parts(self.windows)).items():
                    stage_runs[name].append(value)
        return Measurements(floors=floor_runs, through=through_runs, stages=stage_runs)


async def _settled(value: object) -> object:
    return await value if inspect.isawaitable(value) else value


def floors(python: str) -> dict[str, Probe]:
    return {"tool": McpStdioFloor(python), "model": HttpFloor(python)}


def current_commit(root: Path) -> str:
    """HEAD, marked ``-dirty`` when the working tree differs: the code measured is then not HEAD."""
    head = _git(root, "rev-parse", "--short=12", "HEAD")
    if not head:
        return "unknown"
    return f"{head}-dirty" if _git(root, "status", "--porcelain", "--untracked-files=no") else head


def _git(root: Path, *args: str) -> str:
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv
            ["git", *args],  # noqa: S607 - git from PATH, as in every developer tool here
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m flightdeck.report.perf", description=__doc__.splitlines()[0]
    )
    parser.add_argument("--runs", type=int, default=DEFAULT.runs, help="independent runs (default 5)")
    parser.add_argument("--warmup", type=int, default=DEFAULT.warmup, help="untimed round trips per run")
    parser.add_argument(
        "--iterations", type=int, default=DEFAULT.iterations, help="timed round trips per run"
    )
    parser.add_argument("--out", type=Path, help="where to write perf.json (required without --smoke)")
    parser.add_argument(
        "--doc", type=Path, default=Path("docs/PERF.md"), help="document whose PERF block to rewrite"
    )
    parser.add_argument("--smoke", action="store_true", help="one short run; write nothing")
    args = parser.parse_args(argv)
    if not args.smoke and args.out is None:
        parser.error("--out is required unless --smoke is given")
    if min(args.runs, args.warmup + 1, args.iterations) < 1:
        parser.error("--runs and --iterations must be at least 1, --warmup at least 0")
    return args


def measure(plan: Plan, timer: Timer, command: str) -> PerfReport:
    python = sys.executable
    harness = Harness(plan, timer)
    collected = asyncio.run(
        harness.collect(
            floors(python), through_flightdeck_probes(python), stage_probes(), parts_probes(python)
        )
    )
    return build_perf_report(
        collected,
        machine=describe_machine(),
        commit=current_commit(Path.cwd()),
        runs=plan.runs,
        command=command,
    )


def publish(report: PerfReport, out: Path, doc: Path) -> None:
    write_json(out, report)
    try:
        update_file(doc, DOC_BEGIN, DOC_END, render_perf_table(report))
    except MarkerError as exc:
        sys.stderr.write(f"perf: {exc}; {out} was written, the document was not updated\n")


def main(argv: Sequence[str] | None = None, timer: Timer = time.perf_counter_ns) -> int:
    args = parse_args(argv)
    if args.smoke:
        report = measure(SMOKE, timer, "python -m flightdeck.report.perf --runs 1 --smoke")
    else:
        command = f"python -m flightdeck.report.perf --runs {args.runs} --out {args.out.as_posix()}"
        report = measure(Plan(args.runs, args.warmup, args.iterations), timer, command)
        publish(report, args.out, args.doc)
    sys.stdout.write(render_perf_table(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
