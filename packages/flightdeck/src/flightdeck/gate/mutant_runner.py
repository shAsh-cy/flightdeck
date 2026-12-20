"""Running the gate on every change and strategy, resumably (E2).

Each (change, strategy) runs in a worker subprocess against a patched copy of
subjects/. Rows are appended to the results file after every run, so an
interrupted suite resumes where it stopped and never repeats a finished run.
"""

from __future__ import annotations

import json
import os
import shutil
import statistics
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import msgspec

from flightdeck.contracts.results import (
    Decision,
    GateReport,
    GateResult,
    MissDecision,
    MutantKind,
    MutantRow,
    Strategy,
    StrategySummary,
)
from flightdeck.gate.errors import MutantsFileError, WorkerError
from flightdeck.gate.mutants import Change, apply_patch


@dataclass(frozen=True, slots=True)
class WorkerRequest:
    change: Change
    strategy: Strategy
    subjects: Path
    """The patched copy of subjects/; its ``src`` goes first on PYTHONPATH."""
    factory: str


class WorkerLauncher(Protocol):
    def run(self, request: WorkerRequest) -> GateResult: ...


@dataclass(frozen=True, slots=True)
class SubprocessWorker:
    """Runs ``python -m flightdeck.gate.worker`` with the patched subjects importable."""

    python: str = sys.executable
    timeout_s: float | None = None
    extra_env: Mapping[str, str] = field(default_factory=dict)
    """Variables the worker factory reads (for example the configuration file to load)."""

    def run(self, request: WorkerRequest) -> GateResult:
        src = str(request.subjects / "src")
        inherited = os.environ.get("PYTHONPATH", "")
        env = {
            **os.environ,
            **self.extra_env,
            "PYTHONPATH": os.pathsep.join(p for p in (src, inherited) if p),
        }
        argv = [
            self.python,
            "-m",
            "flightdeck.gate.worker",
            "--factory",
            request.factory,
            "--change",
            request.change.id,
            "--strategy",
            request.strategy.value,
            "--overrides",
            json.dumps(dict(request.change.overrides), sort_keys=True),
        ]
        done = subprocess.run(  # noqa: S603 - fixed argv, no shell
            argv, env=env, capture_output=True, text=True, check=False, timeout=self.timeout_s
        )
        if done.returncode != 0:
            raise WorkerError(
                f"{request.change.id} {request.strategy}: exit {done.returncode}: {done.stderr[-2000:]}"
            )
        try:
            return msgspec.json.decode(done.stdout, type=GateResult)
        except msgspec.DecodeError as error:
            raise WorkerError(
                f"{request.change.id} {request.strategy}: bad worker output: {error}"
            ) from error


@dataclass(frozen=True, slots=True)
class SuiteHeader:
    """GateReport fields that identify a suite run; a resumed file must match them."""

    tier: int
    simulated: bool
    alpha: float
    beta: float
    min_effect: float
    budget_trials: int
    command: str


type Patcher = Callable[[Change, Path], Path]
type Output = Callable[[str], None]


@dataclass(frozen=True, slots=True)
class MutantRunner:
    launcher: WorkerLauncher
    repo_root: Path
    results_path: Path
    factory: str
    header: SuiteHeader
    output: Output
    patcher: Patcher = apply_patch
    seconds_per_trial: float = 1.0
    """Calibrated cost of one candidate trial, for the estimate printed before running."""
    scenarios: Mapping[str, str] = field(default_factory=dict)
    """Change id to the id of the curated scenario drawn from its run."""

    def run(self, changes: Sequence[Change], strategies: Sequence[Strategy]) -> GateReport:
        report = load_report(self.results_path, self.header)
        refreshed = with_decisions(report, changes)
        if refreshed != report:
            report = refreshed
            write_report(self.results_path, report)
        done = {(row.id, row.strategy) for row in report.rows}
        selected = [c for c in changes if c.tier <= self.header.tier]
        pending = [(c, [s for s in strategies if (c.id, s) not in done]) for c in selected]
        pending = [(c, ss) for c, ss in pending if ss]
        self.output(estimate_duration(sum(len(ss) for _, ss in pending), self.header, self.seconds_per_trial))
        for change, todo in pending:
            report = self._run_change(report, change, todo)
        return report

    def _run_change(self, report: GateReport, change: Change, strategies: Sequence[Strategy]) -> GateReport:
        subjects = self.patcher(change, self.repo_root)
        try:
            for strategy in strategies:
                result = self.launcher.run(WorkerRequest(change, strategy, subjects, self.factory))
                row = row_for(change, strategy, result, self.scenarios.get(change.id))
                report = with_row(report, row)
                write_report(self.results_path, report)
                self.output(f"{change.id} {strategy}: {result.decision} after {result.trials} trials")
        finally:
            shutil.rmtree(subjects.parent, ignore_errors=True)
        return report


def estimate_duration(runs: int, header: SuiteHeader, seconds_per_trial: float) -> str:
    """Upper bound: every pending run spends the whole budget."""
    seconds = runs * header.budget_trials * seconds_per_trial
    hours, rest = divmod(int(seconds), 3600)
    return (
        f"estimated duration: at most {hours} h {rest // 60} min for {runs} gate runs "
        f"({header.budget_trials} trials each at {seconds_per_trial:g} s per trial)"
    )


def _miss_decision(change: Change, *, detected: bool) -> MissDecision:
    missed = detected if change.kind is MutantKind.NULL else not detected
    # A miss with no decision written in mutants.toml stays pending until one is.
    return (change.miss_decision or MissDecision.PENDING) if missed else MissDecision.NONE


def with_decisions(report: GateReport, changes: Sequence[Change]) -> GateReport:
    """``report`` with each row's miss decision and note read again from ``changes``.

    A decision is written in mutants.toml after a miss is seen, so a resumed run
    picks it up without repeating the gate run; the measured fields are unchanged."""
    by_id = {change.id: change for change in changes}
    rows = tuple(
        row
        if (change := by_id.get(row.id)) is None
        else msgspec.structs.replace(
            row, miss_decision=_miss_decision(change, detected=row.detected), note=change.note
        )
        for row in report.rows
    )
    return msgspec.structs.replace(report, rows=rows)


def row_for(change: Change, strategy: Strategy, result: GateResult, scenario: str | None = None) -> MutantRow:
    detected = result.decision is Decision.REGRESSION
    miss = _miss_decision(change, detected=detected)
    note = change.note
    return MutantRow(
        id=change.id,
        kind=change.kind,
        subject=change.subject,
        description=change.description,
        expected_failure=change.expected_failure,
        prediction=change.prediction,
        tier=change.tier,
        strategy=strategy,
        decision=result.decision,
        trials=result.trials,
        tokens=result.tokens,
        tasks_replayed_clean=result.tasks_replayed_clean,
        masked=result.masked,
        detected=detected,
        prediction_held=result.decision.value == change.prediction,
        miss_decision=miss,
        note=note,
        scenario=scenario,
        driving_trajectories=result.driving_trajectories,
    )


def summarise(rows: Sequence[MutantRow]) -> tuple[StrategySummary, ...]:
    return tuple(
        _summary(s, [r for r in rows if r.strategy is s])
        for s in Strategy
        if any(r.strategy is s for r in rows)
    )


def _summary(strategy: Strategy, rows: Sequence[MutantRow]) -> StrategySummary:
    mutants = [r for r in rows if r.kind is MutantKind.MUTANT]
    nulls = [r for r in rows if r.kind is MutantKind.NULL]
    return StrategySummary(
        strategy=strategy,
        mutants_detected=sum(r.detected for r in mutants),
        mutants_total=len(mutants),
        false_alarms=sum(r.detected for r in nulls),
        nulls_total=len(nulls),
        inconclusive=sum(r.decision is Decision.INCONCLUSIVE for r in rows),
        trials=sum(r.trials for r in rows),
        tokens=sum(r.tokens for r in rows),
        median_tokens_per_decision=float(statistics.median(r.tokens for r in rows)),
        masked_changes=sum(r.masked for r in rows),
    )


def empty_report(header: SuiteHeader) -> GateReport:
    return GateReport(
        tier=header.tier,
        simulated=header.simulated,
        alpha=header.alpha,
        beta=header.beta,
        min_effect=header.min_effect,
        budget_trials=header.budget_trials,
        strategies=(),
        rows=(),
        command=header.command,
    )


def with_row(report: GateReport, row: MutantRow) -> GateReport:
    rows = (*report.rows, row)
    return msgspec.structs.replace(report, rows=rows, strategies=summarise(rows))


def load_report(path: Path, header: SuiteHeader) -> GateReport:
    """The partial report to resume from, or an empty one. Refuses a file written
    with different gate parameters, which would mix incomparable rows."""
    if not path.exists():
        return empty_report(header)
    try:
        report = msgspec.json.decode(path.read_bytes(), type=GateReport)
    except msgspec.DecodeError as error:
        raise MutantsFileError(f"{path}: not a GateReport: {error}") from error
    expected = empty_report(header)
    fields = ("tier", "simulated", "alpha", "beta", "min_effect", "budget_trials")
    if any(getattr(report, f) != getattr(expected, f) for f in fields):
        raise MutantsFileError(f"{path} was written with other gate parameters; move it away to start over")
    return report


def write_report(path: Path, report: GateReport) -> None:
    """Write atomically so an interrupt never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_bytes(msgspec.json.format(msgspec.json.encode(report), indent=2) + b"\n")
    partial.replace(path)
