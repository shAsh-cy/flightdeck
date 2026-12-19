"""``flightdeck report``: write site/data and, with --readme, the README results block.

The command handler in cli/commands.py calls ``run_report`` with a ReportDeps
that cli/compose.py builds: paths from flightdeck.toml, the data commit, the
statistics bound to flightdeck.stats, trial rows from the run store and the
cassette locations of the mutant runs.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from flightdeck.contracts.config import GateConfig
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.contracts.results import Scenario
from flightdeck.report.evidence import ResultsDir, build_evidence
from flightdeck.report.readme import render_results_block, update_readme
from flightdeck.report.reliability import StatsFns, TrialRow, build_reliability
from flightdeck.report.scenarios import CURATED, ScenarioSpec, curated_scenario, diff_command, select_pair
from flightdeck.report.site import SiteInputs, write_site_data


class ReportDeps(Protocol):
    @property
    def repo_root(self) -> Path:
        """Paths in public text (sources, diff commands) are relative to this."""
        ...

    @property
    def results(self) -> ResultsDir: ...

    @property
    def site_data_dir(self) -> Path: ...

    @property
    def readme_path(self) -> Path: ...

    @property
    def data_commit(self) -> str:
        """The last commit that changed results/."""
        ...

    @property
    def stats(self) -> StatsFns: ...

    @property
    def gate(self) -> GateConfig: ...

    def trial_rows(self) -> Sequence[TrialRow]:
        """Reliability trials from the run store (E4a, E4b); empty when none were run."""
        ...

    def scenario_roots(self, spec: ScenarioSpec) -> tuple[Path, Path] | None:
        """(baseline corpus root, candidate corpus root) of the run that ``spec`` draws from,
        or None when that run does not exist yet."""
        ...

    def label_corpus(self) -> Sequence[Path]:
        """Cassette directories the labelling set is drawn from."""
        ...


def add_report_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--readme", action="store_true", help="also rewrite the results block in README.md")


def curated_scenarios(deps: ReportDeps) -> tuple[Scenario, ...]:
    """The curated scenarios whose runs exist and contain a pair showing the expected failure."""
    scenarios = []
    for spec in CURATED:
        roots = deps.scenario_roots(spec)
        pair = None if roots is None else select_pair(spec, *roots)
        if pair is not None:
            scenarios.append(curated_scenario(spec, pair, diff_command(pair, deps.repo_root)))
    return tuple(scenarios)


def run_report(args: argparse.Namespace, deps: ReportDeps) -> ExitCode:
    reliability = build_reliability(deps.trial_rows(), deps.stats)
    inputs = SiteInputs(
        data_commit=deps.data_commit,
        results=deps.results,
        reliability=reliability,
        scenarios=curated_scenarios(deps),
        label_corpus=deps.label_corpus(),
        gate=deps.gate,
    )
    write_site_data(deps.site_data_dir, inputs)
    if args.readme:
        block = render_results_block(build_evidence(deps.results), reliability, deps.data_commit)
        update_readme(deps.readme_path, block)
    return ExitCode.OK
