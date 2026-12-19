"""The four evidence items on the landing page, each read from one results file.

A missing file means the experiment was not run: the item says so and gives
the command. A file that exists but does not decode is an error, never
silently reported as not run.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

import msgspec

from flightdeck.contracts.results import (
    Evidence,
    EvidenceItem,
    GateReport,
    PerfReport,
    RunStatus,
    Strategy,
    StrategySummary,
)
from flightdeck.report.errors import ResultsFileError
from flightdeck.report.perf_model import TOOL_OVERHEAD_P50, milliseconds

FIDELITY_FILE: Final[str] = "replay-fidelity.json"
MUTANTS_FILE: Final[str] = "mutants.json"
PERF_FILE: Final[str] = "perf.json"
FIDELITY_COMMAND: Final[str] = "flightdeck replay --corpus sim --all --json"
MUTANTS_COMMAND: Final[str] = "make mutants"
PERF_COMMAND: Final[str] = "make perf"
HEADLINE: Final[Strategy] = Strategy.SEQUENTIAL_IMPACT
"""The strategy whose detection count is the headline; the others are in the detail."""


class FidelitySummary(msgspec.Struct, frozen=True, kw_only=True):
    """The fields of results/replay-fidelity.json the evidence item reads (E1)."""

    total: int
    identical: int
    simulated: bool
    command: str = FIDELITY_COMMAND


@dataclass(frozen=True, slots=True)
class ResultsDir:
    path: Path
    label: str = "results"
    """How the directory is named in public text, relative to the repository root."""

    def source(self, name: str) -> str:
        return f"{self.label}/{name}"

    def load[T](self, name: str, kind: type[T]) -> T | None:
        """Decode ``name`` as ``kind``; None when the file does not exist."""
        path = self.path / name
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            return None
        try:
            return msgspec.json.decode(data, type=kind)
        except msgspec.DecodeError as exc:  # includes ValidationError: valid JSON, wrong shape
            raise ResultsFileError(f"{path}: {exc}") from exc


def not_run(item_id: str, label: str, command: str, source: str) -> EvidenceItem:
    return EvidenceItem(
        id=item_id,
        label=label,
        value="not run",
        detail=f"Run {command} to produce {source}.",
        command=command,
        source=source,
        status=RunStatus.NOT_RUN,
        simulated=False,
    )


def fidelity_item(results: ResultsDir) -> EvidenceItem:
    source = results.source(FIDELITY_FILE)
    summary = results.load(FIDELITY_FILE, FidelitySummary)
    if summary is None:
        return not_run("replay-fidelity", "Replay fidelity", FIDELITY_COMMAND, source)
    return EvidenceItem(
        id="replay-fidelity",
        label="Replay fidelity",
        value=f"{summary.identical} of {summary.total}",
        detail="trajectories replayed with the same hash chain, final state and verdict",
        command=summary.command,
        source=source,
        status=RunStatus.MEASURED,
        simulated=summary.simulated,
    )


def _headline(report: GateReport) -> StrategySummary | None:
    by_strategy = {summary.strategy: summary for summary in report.strategies}
    return by_strategy.get(HEADLINE) or next(iter(report.strategies), None)


def mutants_item(results: ResultsDir, report: GateReport | None) -> EvidenceItem:
    source = results.source(MUTANTS_FILE)
    headline = None if report is None else _headline(report)
    if report is None or headline is None:
        return not_run("mutants-detected", "Mutants detected", MUTANTS_COMMAND, source)
    detail = "; ".join(
        f"{s.strategy.value}: {s.mutants_detected} of {s.mutants_total} mutants, "
        f"{s.false_alarms} of {s.nulls_total} null changes flagged"
        for s in report.strategies
    )
    return EvidenceItem(
        id="mutants-detected",
        label="Mutants detected",
        value=f"{headline.mutants_detected} of {headline.mutants_total}",
        detail=f"{headline.strategy.value} strategy, tier {report.tier}. {detail}",
        command=report.command,
        source=source,
        status=RunStatus.MEASURED,
        simulated=report.simulated,
    )


def tokens_item(results: ResultsDir, report: GateReport | None) -> EvidenceItem:
    source = results.source(MUTANTS_FILE)
    if report is None or not report.strategies:
        return not_run("tokens-per-decision", "Tokens per gate decision", MUTANTS_COMMAND, source)
    value = ", ".join(f"{s.strategy.value} {s.median_tokens_per_decision:.0f}" for s in report.strategies)
    kind = "estimated tokens of the simulated model" if report.simulated else "tokens"
    return EvidenceItem(
        id="tokens-per-decision",
        label="Tokens per gate decision",
        value=value,
        detail=f"median {kind} per gate decision, by strategy",
        command=report.command,
        source=source,
        status=RunStatus.MEASURED,
        simulated=report.simulated,
    )


def overhead_item(results: ResultsDir) -> EvidenceItem:
    source = results.source(PERF_FILE)
    report = results.load(PERF_FILE, PerfReport)
    metric = None if report is None else next((m for m in report.metrics if m.id == TOOL_OVERHEAD_P50), None)
    if report is None or metric is None:
        return not_run("proxy-overhead", "Proxy overhead p50", PERF_COMMAND, source)
    value = metric.value
    met = {True: "met", False: "missed", None: "no target"}[metric.met]
    return EvidenceItem(
        id="proxy-overhead",
        label="Proxy overhead p50",
        value=milliseconds(value.median),
        detail=(
            f"median of {report.runs} runs (min {milliseconds(value.minimum)}, max "
            f"{milliseconds(value.maximum)}) on {report.machine}; target {metric.target}: {met}"
        ),
        command=report.command,
        source=source,
        status=RunStatus.MEASURED,
        simulated=False,
    )


def build_evidence(results: ResultsDir) -> Evidence:
    gate = results.load(MUTANTS_FILE, GateReport)
    return Evidence(
        items=(
            fidelity_item(results),
            mutants_item(results, gate),
            tokens_item(results, gate),
            overhead_item(results),
        )
    )
