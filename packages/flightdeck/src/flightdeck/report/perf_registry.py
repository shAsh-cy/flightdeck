"""Registration points for measurements through Flightdeck (docs/PERF.md).

The harness measures the floors on its own and asks this module for the same
round trips through Flightdeck and for the per-stage timers.
"""

from __future__ import annotations

from collections.abc import Mapping

from flightdeck.report import perf_stages
from flightdeck.report.perf_probes import Probe, StageProbe
from flightdeck.report.perf_through import ModelThrough, ToolThrough


def through_flightdeck_probes(python: str) -> Mapping[str, Probe]:
    """``"tool"``: the MCP SDK client to the floor's server wrapped by ``flightdeck proxy``
    in process mode with a gateway hub; ``"model"``: httpx to the floor's stub through the
    gateway served by uvicorn. Both record, so every stage runs."""
    return {"tool": ToolThrough(python), "model": ModelThrough(python)}


def stage_probes() -> Mapping[str, StageProbe]:
    """One callable per stage in perf_model.STAGES, on a representative tools/call frame."""
    return perf_stages.stage_probes()
