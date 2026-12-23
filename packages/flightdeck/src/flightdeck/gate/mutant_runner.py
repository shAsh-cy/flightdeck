"""Running the gate on every change and strategy, resumably (E2).

Each (change, strategy) runs in a worker subprocess against its own patched copy of
subjects/, several at once. The results file is written after every run, so an
interrupted suite resumes where it stopped. Its rows are reused only while the content
key in it matches (gate.content_key, docs/ADR/0018-mutant-result-reuse.md); with any
other key the suite starts over.
"""

from __future__ import annotations

import json
import os
import shutil
import statistics
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from queue import SimpleQueue
from typing import Final, Protocol

import msgspec

from flightdeck.contracts.ports import TrialKey, TrialRecord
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


@dataclass(frozen=True, slots=True)
class TrialRequest:
    """One trial of the patched agent, recorded outside a gate decision."""

    change: Change
    key: TrialKey
    subjects: Path
    factory: str


class WorkerLauncher(Protocol):
    def run(self, request: WorkerRequest) -> GateResult: ...

    def record(self, request: TrialRequest) -> TrialRecord: ...


@dataclass(frozen=True, slots=True)
class SubprocessWorker:
    """Runs ``python -m flightdeck.gate.worker`` with the patched subjects importable."""

    python: str = sys.executable
    timeout_s: float | None = None
    extra_env: Mapping[str, str] = field(default_factory=dict)
    """Variables the worker factory reads (for example the configuration file to load)."""

    def run(self, request: WorkerRequest) -> GateResult:
        task = ("--strategy", request.strategy.value)
        return self._decode(request, task, GateResult)

    def record(self, request: TrialRequest) -> TrialRecord:
        task = ("--trial", msgspec.json.encode(request.key).decode())
        return self._decode(request, task, TrialRecord)

    def _decode[T](self, request: WorkerRequest | TrialRequest, task: tuple[str, str], shape: type[T]) -> T:
        label = f"{request.change.id} {task[1]}"
        printed = self._launch(request, task, label)
        try:
            return msgspec.json.decode(printed, type=shape)
        except msgspec.DecodeError as error:
            raise WorkerError(f"{label}: bad worker output: {error}") from error

    def _launch(self, request: WorkerRequest | TrialRequest, task: tuple[str, str], label: str) -> str:
        src = str(request.subjects / "src")
        inherited = os.environ.get("PYTHONPATH", "")
        env = {
            **os.environ,
            **self.extra_env,
            "PYTHONPATH": os.pathsep.join(p for p in (src, inherited) if p),
        }
        overrides = json.dumps(dict(request.change.overrides), sort_keys=True)
        argv = [self.python, "-m", "flightdeck.gate.worker", "--factory", request.factory]
        argv += ["--change", request.change.id, *task, "--overrides", overrides]
        done = subprocess.run(  # noqa: S603 - fixed argv, no shell
            argv, env=env, capture_output=True, text=True, check=False, timeout=self.timeout_s
        )
        if done.returncode != 0:
            raise WorkerError(f"{label}: exit {done.returncode}: {done.stderr[-2000:]}")
        return done.stdout


@dataclass(frozen=True, slots=True)
class SuiteHeader:
    """GateReport fields that identify a suite run; rows of a file that differs in any of
    them are not reused."""

    tier: int
    simulated: bool
    alpha: float
    beta: float
    min_effect: float
    budget_trials: int
    command: str
    content_key: str = ""


_IDENTITY: Final = ("tier", "simulated", "alpha", "beta", "min_effect", "budget_trials", "content_key")

type Patcher = Callable[[Change, Path], Path]
type Output = Callable[[str], None]
type Discard = Callable[[Sequence[Change]], None]


def keep_recordings(changes: Sequence[Change]) -> None:
    """The Discard for a run whose recordings go to a new place."""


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
    jobs: int = 1
    """Workers running at once. It changes how long a run takes, never a row."""
    discard: Discard = keep_recordings
    """Removes the changes' recordings from an earlier run, before a run from scratch."""

    def run(self, changes: Sequence[Change], strategies: Sequence[Strategy]) -> GateReport:
        """Complete the results file: rows measured on the same inputs are kept, and with
        any other inputs the suite starts over."""
        report = load_report(self.results_path)
        if report is None:
            return self.run_fresh(changes, strategies)
        if not reusable(report, self.header):
            self.output(f"{self.results_path.name} was measured on other inputs; starting over")
            return self.run_fresh(changes, strategies)
        refreshed = with_decisions(report, changes, self.scenarios)
        if refreshed != report:
            write_report(self.results_path, refreshed)
        return self._complete(refreshed, changes, strategies)

    def run_fresh(self, changes: Sequence[Change], strategies: Sequence[Strategy]) -> GateReport:
        """Run every change under every strategy, whatever the results file holds."""
        report = empty_report(self.header)
        # Written first: once the recordings are gone, no old row may be taken for done.
        write_report(self.results_path, report)
        self.discard(self._selected(changes))
        return self._complete(report, changes, strategies)

    def _selected(self, changes: Sequence[Change]) -> list[Change]:
        return [change for change in changes if change.tier <= self.header.tier]

    def _complete(
        self, report: GateReport, changes: Sequence[Change], strategies: Sequence[Strategy]
    ) -> GateReport:
        done = {(row.id, row.strategy) for row in report.rows}
        runs = [(c, s) for c in self._selected(changes) for s in strategies]
        pending = [(c, s) for c, s in runs if (c.id, s) not in done]
        order = {(c.id, s): n for n, (c, s) in enumerate(runs)}
        self.output(estimate_duration(len(pending), self.header, self.seconds_per_trial, self.jobs))
        for change, strategy, result in self._results(pending):
            row = row_for(change, strategy, result, self.scenarios.get(change.id))
            report = with_row(report, row, order)
            write_report(self.results_path, report)
            self.output(f"{change.id} {strategy}: {result.decision} after {result.trials} trials")
        return report

    def _results(self, pending: Sequence[Run]) -> Iterator[tuple[Change, Strategy, GateResult]]:
        """Each pending run's result as it finishes. After a failure no further run starts;
        the ones under way are still yielded, then the first failure is raised."""
        finished: SimpleQueue[Finished] = SimpleQueue()
        stop = threading.Event()

        def work(change: Change, strategy: Strategy) -> None:
            try:
                result = None if stop.is_set() else self._gate(change, strategy)
                finished.put((change, strategy, result))
            except Exception as error:  # noqa: BLE001 - carried to the main thread and raised there
                stop.set()
                finished.put((change, strategy, error))

        failure: Exception | None = None
        with ThreadPoolExecutor(max_workers=self.jobs) as pool:
            try:
                for run in pending:
                    pool.submit(work, *run)
                for _ in pending:
                    change, strategy, outcome = finished.get()
                    if isinstance(outcome, Exception):
                        failure = failure or outcome
                    elif outcome is not None:
                        yield change, strategy, outcome
            finally:
                stop.set()
        if failure is not None:
            raise failure

    def _gate(self, change: Change, strategy: Strategy) -> GateResult:
        subjects = self.patcher(change, self.repo_root)
        try:
            return self.launcher.run(WorkerRequest(change, strategy, subjects, self.factory))
        finally:
            shutil.rmtree(subjects.parent, ignore_errors=True)


type Run = tuple[Change, Strategy]
type Finished = tuple[Change, Strategy, GateResult | Exception | None]


def estimate_duration(runs: int, header: SuiteHeader, seconds_per_trial: float, jobs: int = 1) -> str:
    """Upper bound: every pending run spends the whole budget."""
    rounds = -(-runs // jobs)
    hours, rest = divmod(int(rounds * header.budget_trials * seconds_per_trial), 3600)
    at_once = "" if jobs == 1 else f", {jobs} runs at once"
    return (
        f"estimated duration: at most {hours} h {rest // 60} min for {runs} gate runs "
        f"({header.budget_trials} trials each at {seconds_per_trial:g} s per trial{at_once})"
    )


def _miss_decision(change: Change, *, detected: bool) -> MissDecision:
    missed = detected if change.kind is MutantKind.NULL else not detected
    # A miss with no decision written in mutants.toml stays pending until one is.
    return (change.miss_decision or MissDecision.PENDING) if missed else MissDecision.NONE


def with_decisions(report: GateReport, changes: Sequence[Change], scenarios: Mapping[str, str]) -> GateReport:
    """``report`` with each row's miss decision, note and scenario read again.

    A decision is written in mutants.toml after a miss is seen, so a resumed run
    picks it up without repeating the gate run; the measured fields are unchanged."""
    by_id = {change.id: change for change in changes}
    rows = tuple(
        row
        if (change := by_id.get(row.id)) is None
        else msgspec.structs.replace(
            row,
            miss_decision=_miss_decision(change, detected=row.detected),
            note=change.note,
            scenario=scenarios.get(row.id),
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
        content_key=header.content_key,
    )


def with_row(report: GateReport, row: MutantRow, order: Mapping[tuple[str, Strategy], int]) -> GateReport:
    """``report`` with ``row`` in its place in ``order``, whenever its run finished."""
    rows = tuple(sorted((*report.rows, row), key=lambda r: order.get((r.id, r.strategy), len(order))))
    return msgspec.structs.replace(report, rows=rows, strategies=summarise(rows))


def load_report(path: Path) -> GateReport | None:
    """The report at ``path``, or None when there is none. A file that is not a report is
    refused rather than replaced: it may not be this suite's to overwrite."""
    if not path.exists():
        return None
    try:
        return msgspec.json.decode(path.read_bytes(), type=GateReport)
    except msgspec.DecodeError as error:
        raise MutantsFileError(f"{path}: not a GateReport: {error}") from error


def reusable(report: GateReport, header: SuiteHeader) -> bool:
    """Whether the rows of ``report`` were measured on the inputs ``header`` names."""
    expected = empty_report(header)
    return all(getattr(report, name) == getattr(expected, name) for name in _IDENTITY)


def write_report(path: Path, report: GateReport) -> None:
    """Write atomically so an interrupt never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_bytes(msgspec.json.format(msgspec.json.encode(report), indent=2) + b"\n")
    partial.replace(path)
