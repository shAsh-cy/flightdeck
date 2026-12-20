"""A worker factory for tests: fake executor, and a marker read from the
``flightdeck_subjects`` package that the worker process imported."""

from __future__ import annotations

import os
from dataclasses import dataclass

from gate_fakes import FakeExecutor, by_agent, fail, ok

from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.ports import TrialKey
from flightdeck.gate.keys import gate_keys
from flightdeck.gate.masking import MaskingAudit
from flightdeck.gate.settings import GateSettings
from flightdeck.gate.worker import WorkerSpec


@dataclass
class Deps:
    executor: FakeExecutor
    settings: GateSettings
    baseline: str
    candidate: str
    keys: tuple[TrialKey, ...]
    masking: MaskingAudit | None = None


def make(spec: WorkerSpec) -> Deps:
    import flightdeck_subjects

    marker = getattr(flightdeck_subjects, "MARKER", "installed")
    told = os.environ.get("FAKE_CANDIDATE") == "fail"
    candidate = fail if told or marker == "broken" or spec.overrides.get("competence", 1.0) < 0.5 else ok
    return Deps(
        executor=FakeExecutor(live=by_agent(ok, candidate), tokens=3),
        settings=GateSettings(mode=Mode.REPLAY, simulated=True),
        baseline="baseline",
        candidate=f"candidate-{marker}",
        keys=gate_keys(["a", "b", "c"], ["clean"], seed=1, trials=8),
    )


def explode(spec: WorkerSpec) -> Deps:
    raise RuntimeError("factory failed")


NOT_CALLABLE = 3
