"""Replay throughput: whole trajectories strictly replayed per second (docs/PERF.md).

The sample is fixed: trial 0 of every task in ``cassettes/sim`` under the two gate fault
plans, copied into a throwaway project. ``flightdeck replay`` runs over it in one process
under perf_trace.py. The time runs from the first trajectory's start to the last one's
end, so start-up is not in it. The stages are the ones that never yield to another
trajectory, so their times add up even though trajectories overlap.
"""

from __future__ import annotations

import asyncio
import shutil
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import msgspec

from flightdeck.report.errors import ReportError
from flightdeck.report.perf_attribution import TRACE_MODULE
from flightdeck.report.perf_model import OTHER, REPLAY, REPLAY_STAGES, TRAJECTORY, part_id
from flightdeck.report.perf_through import checkout, make_project
from flightdeck.report.perf_trace import Span, read_spans

__all__ = ["replay_parts", "replay_times", "sample"]

CORPUS: Final[str] = "sim"
SAMPLE_PLANS: Final[tuple[str, ...]] = ("clean", "mixed-30")
NS_PER_US: Final[float] = 1000.0
NO_PORT: Final[int] = 9
"""The project template names a provider stub; replay never calls it."""


class _Outcome(msgspec.Struct):
    replayed: int
    matched: int


def sample(root: Path) -> list[Path]:
    """The cassette folders replayed, in path order."""
    corpus = root / "cassettes" / CORPUS
    return sorted(m.parent for plan in SAMPLE_PLANS for m in corpus.glob(f"*/*/{plan}/*-t0/manifest.json"))


def replay_times(spans: Sequence[Span], trajectories: int) -> dict[str, float]:
    """Microseconds per trajectory, in all and for each stage of REPLAY_STAGES."""
    whole = [span for span in spans if span[0] == TRAJECTORY]
    if len(whole) != trajectories or not whole:
        raise ReportError(f"{len(whole)} trajectories were traced, {trajectories} were replayed")
    elapsed = max(span[2] for span in whole) - min(span[1] for span in whole)
    per_us = NS_PER_US * trajectories
    times = {TRAJECTORY: elapsed / per_us}
    for stage in REPLAY_STAGES:
        times[stage] = sum(end - start for name, start, end in spans if name == stage) / per_us
    times[OTHER] = times[TRAJECTORY] - sum(times[stage] for stage in REPLAY_STAGES)
    return {part_id(REPLAY, name): value for name, value in times.items()}


def _copy_sample(root: Path, project: Path) -> None:
    folders = sample(root)
    if not folders:
        raise ReportError(f"no cassettes to replay under {root}/cassettes/{CORPUS}")
    for folder in folders:
        shutil.copytree(folder, project / folder.relative_to(root))
    blobs = root / "cassettes" / CORPUS / "blobs"
    if blobs.is_dir():
        shutil.copytree(blobs, project / blobs.relative_to(root))


async def replay_parts(python: str) -> dict[str, float]:
    """One replay of the sample in a fresh process: its times per trajectory."""
    with tempfile.TemporaryDirectory(prefix="flightdeck-perf-replay-") as scratch:
        config = make_project(Path(scratch), NO_PORT)
        _copy_sample(checkout(), config.parent)
        out = Path(scratch) / "replay.spans"
        argv = ["-m", TRACE_MODULE, str(out), "--config", str(config), "replay"]
        process = await asyncio.create_subprocess_exec(
            python, *argv, "--corpus", CORPUS, "--all", "--json", stdout=asyncio.subprocess.PIPE
        )
        stdout, _ = await process.communicate()
        if process.returncode != 0:
            raise ReportError(f"replaying the sample failed with exit code {process.returncode}")
        outcome = msgspec.json.decode(stdout, type=_Outcome)
        if outcome.matched != outcome.replayed:
            raise ReportError(f"only {outcome.matched} of {outcome.replayed} trajectories matched")
        return replay_times(read_spans(out), outcome.replayed)
