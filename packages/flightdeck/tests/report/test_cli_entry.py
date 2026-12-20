"""The report command with a fake ReportDeps."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path

import msgspec

from flightdeck.contracts.config import GateConfig
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.contracts.results import Scenario, ScenarioIndexEntry
from flightdeck.report.cli_entry import add_report_arguments, run_report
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
        wilson=lambda s, n: one,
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
        roots={
            "identical-replay": (root / "base", root / "cand"),
            "schema-drift": (root / "base", root / "cand"),
        },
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


def test_run_report_without_readme_leaves_it_alone(fx) -> None:
    deps = Deps(root=fx.root)
    fx.root.mkdir(parents=True, exist_ok=True)
    parser = argparse.ArgumentParser()
    add_report_arguments(parser)
    assert run_report(parser.parse_args([]), deps) is ExitCode.OK
    assert not (fx.root / "README.md").exists()
    assert (fx.root / "site/data/meta.json").exists()
