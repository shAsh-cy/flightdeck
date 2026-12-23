"""site/data: every file the UI reads, built as contract structs.

Files are written with the deterministic encoder, so regenerating from the same
inputs changes nothing. A results file that does not exist yields the file's
empty, not-run form with its command; no number is ever filled in.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import msgspec

from flightdeck.contracts.config import GateConfig
from flightdeck.contracts.results import (
    GateReport,
    PerfReport,
    ReliabilityReport,
    RunStatus,
    Scenario,
    ScenarioIndexEntry,
    SiteMeta,
    StatsValidation,
)
from flightdeck.report.encoding import write_json
from flightdeck.report.evidence import (
    MUTANTS_COMMAND,
    MUTANTS_FILE,
    PERF_COMMAND,
    PERF_FILE,
    ResultsDir,
    build_evidence,
)
from flightdeck.report.labels import label_set
from flightdeck.report.open_items import STATS_COMMAND, STATS_FILE, build_open_items
from flightdeck.report.scenarios import CURATED

SCHEMA_VERSION: Final[int] = 1
REPORT_COMMAND: Final[str] = "flightdeck report"
NOT_RUN_VERDICT: Final[str] = "not run"
SCENARIO_DIR: Final[str] = "scenarios"


@dataclass(frozen=True, slots=True)
class SiteInputs:
    data_commit: str
    """The last commit that changed results/, supplied by the caller."""
    results: ResultsDir
    reliability: ReliabilityReport
    scenarios: Sequence[Scenario] = ()
    label_corpus: Sequence[Path] = ()
    """Cassette directories the labelling set is drawn from."""
    gate: GateConfig = field(default_factory=GateConfig)
    """Pre-registered gate parameters, shown when the gate report was not run."""


def gate_report(inputs: SiteInputs) -> GateReport:
    report = inputs.results.load(MUTANTS_FILE, GateReport)
    if report is not None:
        # A row with no curated scenario opens the scenario drawn from its own run, if any.
        own = {s.mutant: s.id for s in inputs.scenarios if s.mutant is not None}
        rows = tuple(
            row
            if row.scenario is not None or row.id not in own
            else msgspec.structs.replace(row, scenario=own[row.id])
            for row in report.rows
        )
        return msgspec.structs.replace(report, rows=rows)
    gate = inputs.gate
    return GateReport(
        tier=1,
        simulated=True,
        alpha=gate.alpha,
        beta=gate.beta,
        min_effect=gate.min_effect,
        budget_trials=gate.budget_trials,
        strategies=(),
        rows=(),
        command=MUTANTS_COMMAND,
        status=RunStatus.NOT_RUN,
    )


def stats_report(inputs: SiteInputs) -> StatsValidation:
    report = inputs.results.load(STATS_FILE, StatsValidation)
    if report is not None:
        return report
    gate = inputs.gate
    return StatsValidation(
        alpha=gate.alpha,
        beta=gate.beta,
        min_effect=gate.min_effect,
        budget_trials=gate.budget_trials,
        min_pairs_before_pass=0,
        seed=gate.seed,
        cells=(),
        verdict=NOT_RUN_VERDICT,
        verdict_rule="",
        command=STATS_COMMAND,
        status=RunStatus.NOT_RUN,
    )


def perf_report(inputs: SiteInputs) -> PerfReport:
    report = inputs.results.load(PERF_FILE, PerfReport)
    if report is not None:
        return report
    return PerfReport(
        machine="",
        commit="",
        runs=0,
        metrics=(),
        stage_breakdown_us={},
        command=PERF_COMMAND,
        status=RunStatus.NOT_RUN,
    )


def _write_scenarios(out_dir: Path, scenarios: Sequence[Scenario]) -> list[Path]:
    directory = out_dir / SCENARIO_DIR
    # The curated scenarios first, in their order (the first is the landing view), then the
    # scenarios drawn from other changes' runs, by id.
    rank = {spec.id: n for n, spec in enumerate(CURATED)}
    ordered = sorted(scenarios, key=lambda s: (rank.get(s.id, len(rank)), s.id))
    entries = tuple(
        ScenarioIndexEntry(id=s.id, title=s.title, file=f"{SCENARIO_DIR}/{s.id}.json", curated=s.id in rank)
        for s in ordered
    )
    written = [directory / "index.json"]
    write_json(written[0], entries)
    for scenario in ordered:
        path = directory / f"{scenario.id}.json"
        write_json(path, scenario)
        written.append(path)
    # A scenario dropped from the inputs must not linger in the site.
    for stale in sorted(set(directory.glob("*.json")) - set(written)):
        stale.unlink()
    return written


def write_site_data(out_dir: Path, inputs: SiteInputs) -> tuple[Path, ...]:
    """Write every site file under ``out_dir``. Returns the paths written, in a fixed order."""
    files = {
        "meta.json": SiteMeta(
            schema_version=SCHEMA_VERSION, data_commit=inputs.data_commit, command=REPORT_COMMAND
        ),
        "evidence.json": build_evidence(inputs.results),
        "reliability.json": inputs.reliability,
        "gate.json": gate_report(inputs),
        "labels.json": label_set(inputs.label_corpus),
        "stats.json": stats_report(inputs),
        "perf.json": perf_report(inputs),
        "open-items.json": build_open_items(inputs.results),
    }
    written = []
    for name, value in files.items():
        write_json(out_dir / name, value)
        written.append(out_dir / name)
    written.extend(_write_scenarios(out_dir, inputs.scenarios))
    return tuple(written)
