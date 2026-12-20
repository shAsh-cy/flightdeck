"""Process-mode wiring in the composition root: the proxy's parts and the fault stage."""

from __future__ import annotations

from pathlib import Path

import pytest

from flightdeck.canonical.clock import VirtualClock
from flightdeck.cli import compose
from flightdeck.contracts.errors import ConfigError
from flightdeck.faults import SeededSchedule, load_plan
from flightdeck_core.types import Channel

REPO = Path(__file__).resolve().parents[4]


class OtherSchedule:
    def decide(self, *, channel: Channel, target: str, ordinal: int, attempt: int, eligible: bool) -> None:
        return None


def test_the_fault_stage_takes_only_a_seeded_schedule() -> None:
    loaded = load_plan(REPO / "faultplans" / "mixed-30.toml")
    seeded = SeededSchedule(loaded.plan, loaded.plan_hash, seed=1, subject="s", task="t", trial=0)
    stage = compose.seeded_fault_stage(seeded, VirtualClock(), Channel.TOOL, frozenset({"echo"}))
    assert hasattr(stage, "on_request")
    with pytest.raises(ConfigError, match="SeededSchedule"):
        compose.seeded_fault_stage(OtherSchedule(), VirtualClock(), Channel.TOOL, frozenset())


def test_an_unknown_task_is_a_configuration_error() -> None:
    with pytest.raises(ConfigError, match="no task 'missing'"):
        compose.task_of({}, "missing")
