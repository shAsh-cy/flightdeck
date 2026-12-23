"""Trials recorded for curated scenarios that the gate's own keys do not reach.

The gate runs its fault plans only (clean and mixed-30). A scenario about one fault class
needs a trial under that class's plan: the change's patched agent runs it once, against
the baseline's recording of the same key, into the change's own recordings.
"""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from flightdeck.contracts.ports import TrialKey
from flightdeck.gate.errors import MutantsFileError
from flightdeck.gate.mutant_runner import Output, Patcher, TrialRequest, WorkerLauncher
from flightdeck.gate.mutants import Change, apply_patch


@dataclass(frozen=True, slots=True, kw_only=True)
class ScenarioTrial:
    scenario: str
    change: str
    key: TrialKey
    recorded: bool
    """Whether the change's recordings already hold this trial."""


@dataclass(frozen=True, slots=True)
class ScenarioRecorder:
    launcher: WorkerLauncher
    repo_root: Path
    factory: str
    output: Output
    patcher: Patcher = apply_patch

    def record(self, changes: Sequence[Change], trials: Sequence[ScenarioTrial]) -> None:
        by_id = {change.id: change for change in changes}
        for trial in trials:
            change = by_id.get(trial.change)
            if change is None:
                raise MutantsFileError(
                    f"scenario {trial.scenario} needs change {trial.change}: not in the file"
                )
            self._record(change, trial)

    def _record(self, change: Change, trial: ScenarioTrial) -> None:
        subjects = self.patcher(change, self.repo_root)
        try:
            done = self.launcher.record(TrialRequest(change, trial.key, subjects, self.factory))
        finally:
            shutil.rmtree(subjects.parent, ignore_errors=True)
        key = trial.key
        self.output(
            f"{change.id} {key.task} {key.fault_plan} trial {key.trial}: {done.outcome.verdict}, "
            f"recorded for scenario {trial.scenario}"
        )
