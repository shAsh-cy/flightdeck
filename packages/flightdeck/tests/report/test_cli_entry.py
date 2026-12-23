"""The report command with a fake ReportDeps."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path

import msgspec
import pytest

from flightdeck.contracts.cassette import Verdict
from flightdeck.contracts.config import GateConfig
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.contracts.results import Decision as GateDecision
from flightdeck.contracts.results import (
    GateReport,
    MissDecision,
    MutantKind,
    MutantRow,
    Scenario,
    ScenarioIndexEntry,
    Strategy,
)
from flightdeck.report.cassettes import read_manifest
from flightdeck.report.cli_entry import add_report_arguments, run_report
from flightdeck.report.encoding import write_json
from flightdeck.report.errors import ReportError
from flightdeck.report.evidence import ResultsDir
from flightdeck.report.readme import BEGIN, END
from flightdeck.report.reliability import StatsFns, TrialRow
from flightdeck.report.scenarios import ScenarioSpec


@dataclass(frozen=True)
class Iv:
    estimate: float
    lo: float
    hi: float


def fake_stats() -> StatsFns:
    one = Iv(1.0, 1.0, 1.0)
    return StatsFns(
        pass_hat_k=lambda c, k: one,
        pass_at_k=lambda c, k: one,
        retention=lambda f, c, label: one,
    )


@dataclass
class Deps:
    root: Path
    rows: list[TrialRow] = field(default_factory=list)
    roots: dict[str, tuple[Path, Path]] = field(default_factory=dict)
    labels: list[Path] = field(default_factory=list)

    @property
    def repo_root(self) -> Path:
        return self.root

    @property
    def results(self) -> ResultsDir:
        return ResultsDir(self.root / "results")

    @property
    def site_data_dir(self) -> Path:
        return self.root / "site" / "data"

    @property
    def readme_path(self) -> Path:
        return self.root / "README.md"

    @property
    def data_commit(self) -> str:
        return "feedbee"

    @property
    def stats(self) -> StatsFns:
        return fake_stats()

    @property
    def gate(self) -> GateConfig:
        return GateConfig()

    def trial_rows(self) -> list[TrialRow]:
        return self.rows

    def scenario_roots(self, spec: ScenarioSpec) -> tuple[Path, Path] | None:
        return self.roots.get(spec.id)

    def label_corpus(self) -> list[Path]:
        return self.labels


def test_run_report_writes_site_data_and_readme(fx) -> None:
    root = fx.root
    steps = [fx.final("same")]
    fx.write(steps, corpus="base")
    fx.write(steps, corpus="cand")
    (root / "README.md").write_text(f"{BEGIN}\n{END}\n")
    deps = Deps(
        root=root,
        roots={"identical-replay": (root / "base", root / "cand")},
    )
    parser = argparse.ArgumentParser()
    add_report_arguments(parser)
    assert run_report(parser.parse_args(["--readme"]), deps) is ExitCode.OK
    index = msgspec.json.decode(
        (root / "site/data/scenarios/index.json").read_bytes(), type=tuple[ScenarioIndexEntry, ...]
    )
    assert [entry.id for entry in index] == ["identical-replay"]
    scenario = msgspec.json.decode(
        (root / "site/data/scenarios/identical-replay.json").read_bytes(), type=Scenario
    )
    assert (
        scenario.command
        == "flightdeck diff base/refunds/refunds-01/clean/s1-t0 cand/refunds/refunds-01/clean/s1-t0"
    )
    assert scenario.candidate.tokens == 0
    assert "Data from commit feedbee." in (root / "README.md").read_text()


def test_a_run_that_does_not_show_its_scenario_stops_the_report(fx) -> None:
    root = fx.root
    for corpus in ("base", "cand"):
        fx.write([fx.final("same")], corpus=corpus)
    deps = Deps(root=root, roots={"schema-drift": (root / "base", root / "cand")})
    parser = argparse.ArgumentParser()
    add_report_arguments(parser)
    with pytest.raises(ReportError, match="scenario schema-drift: no pair in cand"):
        run_report(parser.parse_args([]), deps)
    assert not (root / "site").exists(), "nothing is half written"


def test_run_report_without_readme_leaves_it_alone(fx) -> None:
    deps = Deps(root=fx.root)
    fx.root.mkdir(parents=True, exist_ok=True)
    parser = argparse.ArgumentParser()
    add_report_arguments(parser)
    assert run_report(parser.parse_args([]), deps) is ExitCode.OK
    assert not (fx.root / "README.md").exists()
    assert (fx.root / "site/data/meta.json").exists()


def _row(change: str, *, detected: bool, hashes: tuple[str, ...]) -> MutantRow:
    return MutantRow(
        id=change,
        kind=MutantKind.MUTANT,
        subject="refunds",
        description=f"{change} description",
        expected_failure="e",
        prediction="regression",
        tier=1,
        strategy=Strategy.SEQUENTIAL,
        decision=GateDecision.REGRESSION if detected else GateDecision.PASS,
        trials=10,
        tokens=100,
        tasks_replayed_clean=0,
        masked=False,
        detected=detected,
        prediction_held=detected,
        miss_decision=MissDecision.NONE if detected else MissDecision.ACCEPT,
        note="",
        driving_trajectories=hashes,
    )


def test_a_detected_change_without_a_curated_scenario_gets_its_driving_pair(fx) -> None:
    root = fx.root
    base_dir = fx.write([fx.final("a")], corpus="base")
    cand_dir = fx.write([fx.final("b")], corpus="cand", result=fx.outcome(Verdict.FAIL))
    hashes = (read_manifest(base_dir).trajectory_hash, read_manifest(cand_dir).trajectory_hash)
    rows = (
        _row("M02", detected=True, hashes=hashes),
        _row("M06", detected=False, hashes=hashes),
        _row("M13", detected=True, hashes=("0" * 64, "0" * 64)),
    )
    report = GateReport(
        tier=1,
        simulated=True,
        alpha=0.05,
        beta=0.2,
        min_effect=0.2,
        budget_trials=400,
        strategies=(),
        rows=rows,
        command="make mutants",
    )
    write_json(root / "results" / "mutants.json", report)
    deps = Deps(
        root=root, roots={f"change-{c}": (root / "base", root / "cand") for c in ("m02", "m06", "m13")}
    )
    parser = argparse.ArgumentParser()
    add_report_arguments(parser)
    assert run_report(parser.parse_args([]), deps) is ExitCode.OK
    index = msgspec.json.decode(
        (root / "site/data/scenarios/index.json").read_bytes(), type=tuple[ScenarioIndexEntry, ...]
    )
    assert [entry.id for entry in index] == ["change-m02"]
    gate = msgspec.json.decode((root / "site/data/gate.json").read_bytes(), type=GateReport)
    assert [row.scenario for row in gate.rows] == ["change-m02", None, None]
    scenario = msgspec.json.decode((root / "site/data/scenarios/change-m02.json").read_bytes(), type=Scenario)
    assert scenario.gate == "Gate decision on M02: regression under sequential (10 trials)."


def test_gate_sentence_states_each_strategy_and_the_miss_decision() -> None:
    from flightdeck.report.scenarios import gate_sentence

    hit = _row("M07", detected=True, hashes=())
    miss = msgspec.structs.replace(
        _row("M07", detected=False, hashes=()), strategy=Strategy.FIXED_N, trials=384
    )
    assert gate_sentence("M07", (miss, hit)) == (
        "Gate decision on M07: pass under fixed-n (384 trials), regression under sequential (10 trials). "
        "Where it passed, the miss is accepted as below the gate's resolution (docs/MUTANTS.md)."
    )
    assert gate_sentence("M07", (miss,)) == (
        "The gate did not flag M07 under any strategy: pass under fixed-n (384 trials). "
        "The miss is accepted as below the gate's resolution (docs/MUTANTS.md)."
    )
    assert gate_sentence("M07", (hit,)) == "Gate decision on M07: regression under sequential (10 trials)."
    assert gate_sentence("M99", (hit,)) == ""
