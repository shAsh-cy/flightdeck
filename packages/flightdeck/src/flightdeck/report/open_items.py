"""site/data/open-items.json: how far each pre-registered experiment (docs/EXPERIMENTS.md)
got, read from its results files only.

An experiment is complete when its files hold what was pre-registered, whatever the
outcome was. Titles and commands are the ones in docs/EXPERIMENTS.md.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

import msgspec

from flightdeck.contracts.cassette import TrialOutcome, Verdict
from flightdeck.contracts.ports import TrialKey
from flightdeck.contracts.results import (
    ExperimentItem,
    GateReport,
    OpenItems,
    PerfReport,
    ProgressStatus,
    ReplayFidelity,
    StatsValidation,
    Strategy,
)
from flightdeck.report.errors import ResultsFileError
from flightdeck.report.evidence import (
    FIDELITY_COMMAND,
    FIDELITY_FILE,
    MUTANTS_COMMAND,
    MUTANTS_FILE,
    PERF_COMMAND,
    PERF_FILE,
    ResultsDir,
)

TIER2_FILE: Final = "mutants-tier2.json"
TIER2_COMMAND: Final = "make mutants-local"
STATS_FILE: Final = "stats-validation.json"
STATS_COMMAND: Final = "make stats-validate"
HEAD_TO_HEAD_FILE: Final = "head-to-head.json"
HEAD_TO_HEAD_COMMAND: Final = (
    "uv run python scripts/head_to_head.py --recorder-python <mcp-recorder venv>/bin/python "
    "--out results/head-to-head.json"
)
AGREEMENT_FILE: Final = "judge-agreement.json"
AGREEMENT_COMMAND: Final = (
    "flightdeck judge-agreement labels.json --judge .flightdeck-local/judge-labels.json --json "
    "> results/judge-agreement.json"
)
EXPERIMENTS_DIR: Final = "experiments"
NO_FILE: Final = "Not run."


@dataclass(frozen=True, slots=True)
class Progress:
    status: ProgressStatus
    detail: str
    command: str
    source: str | None = None


def _progress(status: ProgressStatus, detail: str, command: str, source: str | None = None) -> Progress:
    return Progress(status=status, detail=detail, command=command, source=source)


def _not_run(command: str, detail: str = NO_FILE) -> Progress:
    return _progress(ProgressStatus.NOT_RUN, detail, command)


def replay_fidelity(results: ResultsDir) -> Progress:
    report = results.load(FIDELITY_FILE, ReplayFidelity)
    if report is None or report.replayed == 0:
        return _not_run(FIDELITY_COMMAND)
    detail = f"{report.matched} of {report.replayed} recorded trajectories matched on replay."
    return _progress(ProgressStatus.COMPLETE, detail, FIDELITY_COMMAND, results.source(FIDELITY_FILE))


def _finished(report: GateReport | None) -> bool:
    """Every change in the file has a row for every strategy (the suite appends row by row)."""
    if report is None or not report.rows:
        return False
    return len({(row.id, row.strategy) for row in report.rows}) == len(Strategy) * len(
        {row.id for row in report.rows}
    )


def gate_teeth(results: ResultsDir) -> Progress:
    tiers = [
        ("Tier 1 (simulated model)", MUTANTS_FILE, MUTANTS_COMMAND),
        ("Tier 2 (local model)", TIER2_FILE, TIER2_COMMAND),
    ]
    reports = [results.load(name, GateReport) for _, name, _ in tiers]
    done = [_finished(report) for report in reports]
    started = [name for (_, name, _), report in zip(tiers, reports, strict=True) if report is not None]
    if not started:
        return _not_run(MUTANTS_COMMAND)
    words = [
        "complete" if ok else "started" if report else "not run"
        for ok, report in zip(done, reports, strict=True)
    ]
    detail = "; ".join(f"{tier}: {word}" for (tier, _, _), word in zip(tiers, words, strict=True)) + "."
    # The command of the first tier still to finish; the last one's when both are done.
    command = next((c for (_, _, c), ok in zip(tiers, done, strict=True) if not ok), TIER2_COMMAND)
    status = ProgressStatus.COMPLETE if all(done) else ProgressStatus.PARTIAL
    return _progress(status, detail, command, results.source(started[-1]))


def sequential_validity(results: ResultsDir) -> Progress:
    report = results.load(STATS_FILE, StatsValidation)
    if report is None or not report.cells:
        return _not_run(STATS_COMMAND)
    detail = f"{len(report.cells)} cells simulated, verdict {report.verdict}."
    return _progress(ProgressStatus.COMPLETE, detail, STATS_COMMAND, results.source(STATS_FILE))


class _Line(msgspec.Struct, frozen=True, kw_only=True):
    """The fields of one results/experiments line that say whether a trial is done."""

    simulated: bool
    key: TrialKey
    outcome: TrialOutcome


@dataclass(frozen=True, slots=True)
class Reliability:
    """E4a or E4b: ``trials`` pre-registered trials of one real model."""

    experiment: str
    trials: int
    command: str

    def __call__(self, results: ResultsDir) -> Progress:
        folder = results.path / EXPERIMENTS_DIR
        files = {
            p.name: self._completed(p.name, p.read_bytes()) for p in folder.glob(f"{self.experiment}-*.jsonl")
        }
        best = max(sorted(files), key=lambda name: files[name], default=None)
        if best is None or files[best] == 0:
            return _not_run(self.command)
        done = files[best]
        detail = f"{min(done, self.trials)} of {self.trials} trials with one model."
        status = ProgressStatus.COMPLETE if done >= self.trials else ProgressStatus.PARTIAL
        return _progress(status, detail, self.command, results.source(f"{EXPERIMENTS_DIR}/{best}"))

    def _completed(self, name: str, data: bytes) -> int:
        """Distinct trials with an outcome. Errored ones have none, and the simulated
        model's are not what the experiment measures."""
        try:
            lines = [msgspec.json.decode(line, type=_Line) for line in data.splitlines()]
        except msgspec.DecodeError as exc:
            raise ResultsFileError(f"{name}: {exc}") from exc
        return len(
            {line.key for line in lines if not line.simulated and line.outcome.verdict is not Verdict.ERRORED}
        )


def proxy_overhead(results: ResultsDir) -> Progress:
    report = results.load(PERF_FILE, PerfReport)
    if report is None or not report.metrics:
        return _not_run(PERF_COMMAND)
    missed = sum(metric.met is False for metric in report.metrics)
    detail = f"{report.runs} runs; {missed} of the targets missed." if missed else f"{report.runs} runs."
    return _progress(ProgressStatus.COMPLETE, detail, PERF_COMMAND, results.source(PERF_FILE))


def head_to_head(results: ResultsDir) -> Progress:
    if results.load(HEAD_TO_HEAD_FILE, dict[str, object]) is None:
        return _not_run(HEAD_TO_HEAD_COMMAND)
    detail = "Measured against one other record and replay tool."
    return _progress(ProgressStatus.COMPLETE, detail, HEAD_TO_HEAD_COMMAND, results.source(HEAD_TO_HEAD_FILE))


class _Agreement(msgspec.Struct, frozen=True, kw_only=True):
    """``flightdeck judge-agreement --json``. It refuses fewer than 30 shared labels."""

    kappa: float
    n: int


def judge_agreement(results: ResultsDir) -> Progress:
    report = results.load(AGREEMENT_FILE, _Agreement)
    if report is None:
        return _not_run(AGREEMENT_COMMAND, "Not run: it waits for the owner's labels.")
    detail = f"Cohen's kappa over {report.n} trajectories labelled by the owner and the judge."
    return _progress(ProgressStatus.COMPLETE, detail, AGREEMENT_COMMAND, results.source(AGREEMENT_FILE))


@dataclass(frozen=True, slots=True)
class Part:
    """An experiment, or one part of one, as docs/EXPERIMENTS.md names it."""

    id: str
    experiment: str
    title: str
    progress: Callable[[ResultsDir], Progress]


PARTS: Final[tuple[Part, ...]] = (
    Part("E1", "E1", "Replay fidelity and masking", replay_fidelity),
    Part("E2", "E2", "Gate teeth and cost", gate_teeth),
    Part("E3", "E3", "Sequential test validity", sequential_validity),
    Part("E4a", "E4", "Reliability, local model", Reliability("E4a", 576, "make exp-local")),
    Part(
        "E4b",
        "E4",
        "Reliability, Groq free tier",
        Reliability("E4b", 192, "make exp-groq MODEL=<groq model id>"),
    ),
    Part("E5", "E5", "Proxy overhead", proxy_overhead),
    Part("E6", "E6", "Head-to-head", head_to_head),
    Part("E7", "E7", "Judge agreement", judge_agreement),
)


def build_open_items(results: ResultsDir) -> OpenItems:
    items = []
    for part in PARTS:
        found = part.progress(results)
        items.append(
            ExperimentItem(
                id=part.id,
                experiment=part.experiment,
                title=part.title,
                status=found.status,
                detail=found.detail,
                command=found.command,
                source=found.source,
            )
        )
    experiments = {item.experiment for item in items}
    unfinished = {item.experiment for item in items if item.status is not ProgressStatus.COMPLETE}
    return OpenItems(items=tuple(items), complete=len(experiments - unfinished), total=len(experiments))


__all__ = ["PARTS", "Progress", "build_open_items"]
