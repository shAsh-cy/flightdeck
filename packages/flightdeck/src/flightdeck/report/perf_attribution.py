"""Where the overhead through Flightdeck goes (docs/PERF.md, "Attribution").

A traced session runs the same round trips as the through-Flightdeck probes with the
gateway and the proxy started by perf_trace.py. Each client call is a window on the
machine's monotonic clock; the spans that start inside it are nested by time, and each
name gets its exclusive time, so nothing is counted twice. ``loop`` is the time between
the proxy's outermost spans: event loop turns, task switches and code no span covers.

On the tool channel two legs exist without Flightdeck's work as well: the client to the
proxy and the proxy to the server. Together they are the floor plus one more stdio hop.
That hop is measured on its own, as the overhead of a relay that only copies bytes
(``relay_hop``). Whatever the parts do not add up to is published as ``unattributed``.
"""

from __future__ import annotations

import statistics
import tempfile
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Final

from flightdeck.report.perf_model import LOOP, PARTS, RELAY_HOP, part_id, percentile
from flightdeck.report.perf_probes import McpStdioFloor, Probe
from flightdeck.report.perf_through import Launch
from flightdeck.report.perf_trace import Span, read_spans

__all__ = ["TRACE_MODULE", "Window", "Windows", "channel_parts", "exclusive_times", "parts_of", "relay_parts"]

type Window = tuple[int, int]
"""Start and end of one client call in monotonic nanoseconds."""
type Windows = Callable[[Probe], Awaitable[Sequence[Window]]]
"""Runs a probe's warm-up and timed round trips and returns the timed windows."""

TRACE_MODULE: Final[str] = "flightdeck.report.perf_trace"
NS_PER_US: Final[float] = 1000.0


def exclusive_times(window: Window, spans: Sequence[Span]) -> dict[str, int]:
    """Nanoseconds per span name, without the time of spans nested inside. ``spans`` start
    inside ``window`` and are sorted by start; an end after the window is cut to it."""
    times: dict[str, int] = defaultdict(int)
    open_spans: list[tuple[str, int]] = []
    covered = spans[0][1] if spans else window[1]
    for name, start, raw_end in spans:
        end = min(raw_end, window[1])
        while open_spans and open_spans[-1][1] <= start:
            open_spans.pop()
        times[name] += end - start
        if open_spans:
            times[open_spans[-1][0]] -= end - start
        else:
            times[LOOP] += max(0, start - covered)
        covered = max(covered, end)
        open_spans.append((name, end))
    return dict(times)


def parts_of(channel: str, windows: Sequence[Window], spans: Sequence[Span]) -> dict[str, float]:
    """Median microseconds per call of every traced part of ``channel``; a part that did
    not run in a call counts as zero there."""
    ordered = sorted(spans, key=lambda span: (span[1], -span[2]))
    starts = [span[1] for span in ordered]
    calls = [
        exclusive_times((start, end), ordered[bisect_left(starts, start) : bisect_left(starts, end)])
        for start, end in windows
    ]
    return {
        part: statistics.median(call.get(part, 0) for call in calls) / NS_PER_US
        for part in PARTS[channel]
        if part != RELAY_HOP
    }


def _collected(folder: Path) -> list[Span]:
    return [span for path in sorted(folder.iterdir()) for span in read_spans(path)]


async def channel_parts(channel: str, probe: Callable[[Launch], Probe], windows: Windows) -> dict[str, float]:
    """One traced session of ``channel``: its parts by published name, in microseconds."""
    with tempfile.TemporaryDirectory(prefix="flightdeck-perf-spans-") as folder:

        def launch(role: str) -> list[str]:
            return ["-m", TRACE_MODULE, str(Path(folder) / f"{role}.spans")]

        timed = await windows(probe(launch))
        # The processes stopped with the session, so their span files are complete.
        parts = parts_of(channel, timed, _collected(Path(folder)))
    return {part_id(channel, name): value for name, value in parts.items()}


def _p50_us(windows: Sequence[Window]) -> float:
    return percentile([(end - start) / NS_PER_US for start, end in windows], 0.50)


async def relay_parts(python: str, windows: Windows) -> dict[str, float]:
    """What a process that only copies bytes adds to the tool floor, measured back to back."""
    floor = _p50_us(await windows(McpStdioFloor(python)))
    relayed = _p50_us(await windows(McpStdioFloor(python, "relay")))
    return {part_id("tool", RELAY_HOP): relayed - floor}
