"""Owner-run reliability experiments (E4a, E4b): estimate, run resumably, write results
incrementally to results/experiments/<id>-<model>.jsonl and to the run store."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import msgspec

from flightdeck.canonical.json import canonical
from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.config import Limits, ProviderConfig
from flightdeck.runner.batch import Batch, BatchSummary, stored_trial
from flightdeck.runner.harness import Harness
from flightdeck.runner.plan import ExperimentDef, SpecFactory
from flightdeck.runner.spec import TrialResult
from flightdeck.runner.store import NewRun, RunKind, RunRow, RunState, SqliteRunStore, StoredTrial

CALLS_PER_TRIAL: Final = 5
"""Model calls in a typical trial; used only to turn request limits into a duration. The
384 gate trajectories in cassettes/sim make 4.8 on average."""
TOKENS_PER_TRIAL: Final = 4000
"""Prompt and completion tokens of a typical trial, for the token limits: the mean over
the same trajectories is 3982, as the simulated model counts them (a quarter of the
characters). A real model's tokeniser differs, so the estimate is a rough one."""
DEFAULT_SECONDS_PER_TRIAL: Final[Mapping[str, float]] = {"simulated": 0.05, "openai": 90.0}
"""Without calibration. ADR 0008 measured about 17 s per local model request, and a
trial makes about CALLS_PER_TRIAL of them."""


class Estimate(msgspec.Struct, frozen=True, kw_only=True):
    trials: int
    seconds: float
    source: str
    """"calibration" (.flightdeck-local/calibration.json) or "config defaults"."""


def estimate_duration(
    trials: int, provider: str, config: ProviderConfig, calibration: Mapping[str, float] | None
) -> Estimate:
    """Seconds for ``trials`` trials: per-trial time divided by concurrency, and never less
    than the provider's request and token limits allow."""
    calibrated = None if calibration is None else calibration.get(provider)
    per_trial = calibrated if calibrated is not None else DEFAULT_SECONDS_PER_TRIAL[config.kind]
    seconds = trials * per_trial / config.concurrency
    seconds = max(seconds, _limited_seconds(trials, config.limits))
    source = "calibration" if calibrated is not None else "config defaults"
    return Estimate(trials=trials, seconds=seconds, source=source)


def _limited_seconds(trials: int, limits: Limits) -> float:
    """The least time the slowest of ``limits`` allows; 0 without limits."""
    requests, tokens = trials * CALLS_PER_TRIAL, trials * TOKENS_PER_TRIAL
    bounds = (
        (requests, limits.requests_per_minute, 60),
        (requests, limits.requests_per_day, 86400),
        (tokens, limits.tokens_per_minute, 60),
        (tokens, limits.tokens_per_day, 86400),
    )
    return max((need / limit * window for need, limit, window in bounds if limit is not None), default=0.0)


def format_duration(seconds: float) -> str:
    minutes = math.ceil(seconds / 60)
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    if hours < 48:
        return f"{hours} h {rest} min"
    return f"{hours / 24:.1f} days"


def results_path(results_dir: Path, experiment_id: str, model: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", model)
    return results_dir / "experiments" / f"{experiment_id}-{safe}.jsonl"


@dataclass(frozen=True, slots=True, kw_only=True)
class ResultsFile:
    """One canonical JSON line per trial. Appended as trials finish; rewritten in key
    order from the run store when the run completes, so the final file is deterministic."""

    path: Path
    run: RunRow
    experiment: str

    def line(self, trial: StoredTrial) -> bytes:
        record: dict[str, object] = {
            "experiment": self.experiment,
            "provider": self.run.provider,
            "model": self.run.model,
            "simulated": self.run.simulated,
            "agent": trial.agent,
            "key": msgspec.to_builtins(trial.key),
            "outcome": msgspec.to_builtins(trial.outcome),
            "trajectory_hash": trial.trajectory_hash,
        }
        return canonical(record) + b"\n"

    def append(self, result: TrialResult) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("ab") as out:
            out.write(self.line(stored_trial(self.run.run_id, result)))

    def rewrite(self, trials: Iterable[StoredTrial]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        staging = self.path.with_name(self.path.name + ".tmp")
        staging.write_bytes(b"".join(self.line(t) for t in trials))
        staging.replace(self.path)


def open_run(
    store: SqliteRunStore, factory: SpecFactory, suite: str, experiment: ExperimentDef, *, resume: bool
) -> RunRow:
    """The run to continue when resuming (if one is unfinished), otherwise a new one."""
    config: dict[str, object] = {
        "experiment": experiment.id,
        "provider": factory.recorded_provider,
        "model": factory.model,
        "agent": factory.agent_id,
    }
    found = store.find_resumable(suite, RunKind.EXPERIMENT, config) if resume else None
    if found is not None:
        return found
    new = NewRun(
        suite=suite,
        kind=RunKind.EXPERIMENT,
        agent=factory.agent_id,
        model=factory.model,
        provider=factory.provider,
        simulated=factory.simulated,
        config=config,
    )
    return store.create_run(new)


async def run_experiment(
    store: SqliteRunStore,
    harness: Harness,
    factory: SpecFactory,
    experiment: ExperimentDef,
    run: RunRow,
    results: ResultsFile,
) -> BatchSummary:
    """Run the experiment's trials in ``run``. QuotaExhaustedError leaves it resumable, and
    so do errored trials: they have no outcome, so ``--resume`` runs them again instead
    of starting a new run from the first trial."""
    tasks = [factory.task(task_id) for task_id in sorted(factory.tasks)]
    specs = [factory.spec(run.run_id, key, Mode.RECORD) for key in experiment.keys(tasks)]
    summary = await Batch(store, harness, run.run_id, results.append).execute(specs)
    results.rewrite(store.trials(run.run_id))
    if store.errored_count(run.run_id):
        store.set_status(run.run_id, RunState.RESUMABLE)
    return summary


__all__ = [
    "Estimate",
    "ResultsFile",
    "estimate_duration",
    "format_duration",
    "open_run",
    "results_path",
    "run_experiment",
]
