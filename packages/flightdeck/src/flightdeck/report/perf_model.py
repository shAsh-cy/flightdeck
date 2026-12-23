"""Perf metric ids, targets and summaries (docs/EXPERIMENTS.md E5).

Pure values and arithmetic, shared by the harness, the evidence item and
docs/PERF.md, so they never disagree about what a metric means.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from typing import Final

from flightdeck.contracts.results import Distribution
from flightdeck.report.encoding import round4

UNIT: Final[str] = "us"
RATE_UNIT: Final[str] = "trajectories/s"
TOOL_FLOOR_P50: Final[str] = "tool_floor_p50"
TOOL_FLOOR_P99: Final[str] = "tool_floor_p99"
MODEL_FLOOR_P50: Final[str] = "model_floor_p50"
MODEL_FLOOR_P99: Final[str] = "model_floor_p99"
TOOL_OVERHEAD_P50: Final[str] = "tool_overhead_p50"
TOOL_OVERHEAD_P99: Final[str] = "tool_overhead_p99"
MODEL_OVERHEAD_P50: Final[str] = "model_overhead_p50"
MODEL_OVERHEAD_P99: Final[str] = "model_overhead_p99"

STAGES: Final[tuple[str, ...]] = (
    "framing",
    "normalise_hash",
    "redaction",
    "cassette",
    "cassette_lookup",
    "fault_decision",
    "forward",
    "spool",
)
"""The per-stage breakdown E5 asks for, in pipeline order. ``cassette`` is the write of a
recording, ``cassette_lookup`` the exact lookup of a replay."""

LOOP: Final[str] = "loop"
RELAY_HOP: Final[str] = "relay_hop"
UNATTRIBUTED: Final[str] = "unattributed"
PARTS: Final[Mapping[str, tuple[str, ...]]] = {
    "tool": ("framing", "redaction", "key", "ticket", "hub", "cassette", "spool", "faults", LOOP, RELAY_HOP),
    "model": ("handler", "redaction", "key", "cassette", "faults", "quota", "provider", "upstream"),
}
"""Per channel, the parts of the overhead in the order a request meets them. The spans
``server`` and ``write`` are left out on the tool channel: they are the stdio legs the
floor and ``relay_hop`` already measure."""

REPLAY: Final[str] = "replay"
REPLAY_THROUGHPUT: Final[str] = "replay_throughput"
TRAJECTORY: Final[str] = "trajectory"
OTHER: Final[str] = "other"
REPLAY_STAGES: Final[tuple[str, ...]] = ("seed_state", "load_cassette", "redaction", "key", "lookup")

P50_TARGET: Final[str] = "at most 1 ms or 10% of the floor, whichever is larger"
P99_TARGET: Final[str] = "at most 3 times the p50 overhead"
NO_TARGET: Final[str] = "none (floor)"
NO_REPLAY_TARGET: Final[str] = "none"
P50_ABSOLUTE_US: Final[float] = 1000.0
P50_RELATIVE: Final[float] = 0.10
P99_FACTOR: Final[float] = 3.0


def percentile(samples: Sequence[float], fraction: float) -> float:
    """Nearest-rank percentile: the smallest sample with at least ``fraction`` of samples at or below it."""
    if not samples:
        raise ValueError("percentile of no samples")
    ordered = sorted(samples)
    rank = max(1, math.ceil(len(ordered) * fraction))
    return ordered[rank - 1]


def part_id(channel: str, part: str) -> str:
    """The name of a part in ``stage_breakdown_us``, for example ``tool.ticket``."""
    return f"{channel}.{part}"


def distribution(values: Sequence[float], unit: str = UNIT) -> Distribution:
    """Median with minimum and maximum across runs, rounded for publication."""
    return Distribution(
        median=round4(statistics.median(values)),
        minimum=round4(min(values)),
        maximum=round4(max(values)),
        unit=unit,
    )


def p50_met(overhead_us: float, floor_us: float) -> bool:
    return overhead_us <= max(P50_ABSOLUTE_US, P50_RELATIVE * floor_us)


def p99_met(overhead_p99_us: float, overhead_p50_us: float) -> bool:
    return overhead_p99_us <= P99_FACTOR * max(overhead_p50_us, 0.0)


def milliseconds(microseconds: float) -> str:
    return f"{microseconds / 1000:.3f} ms"
