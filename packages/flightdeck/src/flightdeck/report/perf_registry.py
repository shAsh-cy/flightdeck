"""Registration points for measurements through Flightdeck (filled in at integration).

The proxy and gateway are built in parallel with the harness, so the harness
measures the floors on its own and asks this module for everything else.
Until the lead fills these in, perf.json holds the floors only and the
overhead evidence item reads "not run".
"""

from __future__ import annotations

from collections.abc import Mapping

from flightdeck.report.perf_probes import Probe, StageProbe


def through_flightdeck_probes(python: str) -> Mapping[str, Probe]:
    """REGISTRATION POINT. Probes for the same round trips as the floors, through Flightdeck.

    Keys: ``"tool"`` (the MCP SDK client talking to the same echo server wrapped by
    ``flightdeck proxy``, started with ``python``) and ``"model"`` (httpx to the same
    stub through the gateway). Each must exercise the full pipeline in record mode.
    """
    del python
    return {}


def stage_probes() -> Mapping[str, StageProbe]:
    """REGISTRATION POINT. One callable per stage in perf_model.STAGES (framing,
    normalise_hash, redaction, cassette, fault_decision, forward), each running that
    stage once on a representative tools/call frame."""
    return {}
