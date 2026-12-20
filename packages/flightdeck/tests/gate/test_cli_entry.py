"""run_gate and run_mutants against fake dependencies."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import msgspec
import pytest
from gate_fakes import FakeExecutor, by_agent, duplicate, fail, ok

from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.config import GateConfig
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.contracts.results import Decision, GateReport, GateResult, Strategy
from flightdeck.gate.cli_entry import EXIT_FOR, run_gate, run_mutants
from flightdeck.gate.mutant_runner import WorkerRequest


@dataclass
class Deps:
    executor_: FakeExecutor
    config: GateConfig = field(default_factory=GateConfig)
    simulated: bool = True
    lines: list[str] = field(default_factory=list)
    modes: list[Mode] = field(default_factory=list)

    def executor(self, mode: Mode) -> FakeExecutor:
        self.modes.append(mode)
        return self.executor_

    def task_ids(self) -> Sequence[str]:
        return [f"t{i}" for i in range(24)]

    def output(self, text: str) -> None:
        self.lines.append(text)


BASE_ARGS = ["--baseline", "baseline", "--candidate", "candidate"]


@pytest.mark.parametrize(
    ("candidate", "code"),
    [(fail, ExitCode.REGRESSION), (ok, ExitCode.OK), (duplicate, ExitCode.REGRESSION)],
)
def test_exit_codes_follow_the_decision(candidate, code: ExitCode) -> None:
    deps = Deps(FakeExecutor(live=by_agent(ok, candidate)))
    assert run_gate([*BASE_ARGS, "--strategy", "sequential"], deps) == code
    assert deps.modes == [Mode.REPLAY_THEN_LIVE]


def test_pass_exits_zero_and_prints_a_summary_line() -> None:
    deps = Deps(FakeExecutor(live=by_agent(fail, ok)))
    assert run_gate(BASE_ARGS, deps) == ExitCode.OK
    # Four improvements cross B; the pass waits for one full round of 24 x 2 strata.
    assert deps.lines[0].startswith("pass: sequential-impact, 48 candidate trials, 480 tokens;")


def test_budget_exhaustion_exits_two() -> None:
    deps = Deps(FakeExecutor(live=by_agent(ok, ok)), config=GateConfig(budget_trials=5))
    assert run_gate(BASE_ARGS, deps) == ExitCode.INCONCLUSIVE


def test_exit_code_table_is_the_documented_one() -> None:
    assert {d: int(c) for d, c in EXIT_FOR.items()} == {
        Decision.PASS: 0,
        Decision.REGRESSION: 1,
        Decision.INCONCLUSIVE: 2,
        Decision.ERROR: 3,
    }


def test_json_prints_the_gate_result() -> None:
    deps = Deps(FakeExecutor(live=by_agent(ok, fail)))
    assert (
        run_gate([*BASE_ARGS, "--json", "--strategy", "fixed-n", "--mode", "replay"], deps)
        == ExitCode.REGRESSION
    )
    result = msgspec.json.decode(deps.lines[0], type=GateResult)
    assert (result.strategy, result.decision, result.simulated) == (
        Strategy.FIXED_N,
        Decision.REGRESSION,
        True,
    )
    assert result.trials == 24 * 2 * 8
    assert deps.modes == [Mode.REPLAY]


def test_explore_mode_is_refused_with_exit_code_three() -> None:
    deps = Deps(FakeExecutor(live=by_agent(ok, ok)))
    assert run_gate([*BASE_ARGS, "--mode", "explore"], deps) == ExitCode.ERROR
    assert "refuses cassette mode explore" in deps.lines[0]
    assert deps.modes == []


@pytest.mark.parametrize(
    "args", [[], ["--baseline", "b"], [*BASE_ARGS, "--strategy", "nope"], [*BASE_ARGS, "--x"]]
)
def test_usage_errors_exit_64_not_2(args: list[str]) -> None:
    deps = Deps(FakeExecutor(live=by_agent(ok, ok)))
    assert run_gate(args, deps) == ExitCode.USAGE
    assert deps.lines[0].startswith("usage error")


@dataclass
class MutantDepsFake:
    repo_root: Path
    worker_factory: str = "fake:make"
    config: GateConfig = field(default_factory=GateConfig)
    simulated: bool = True
    lines: list[str] = field(default_factory=list)
    requests: list[WorkerRequest] = field(default_factory=list)
    scenarios: dict[str, str] = field(default_factory=lambda: {"M16": "weaker-model"})

    @property
    def launcher(self) -> MutantDepsFake:
        return self

    def run(self, request: WorkerRequest) -> GateResult:
        import asyncio

        from flightdeck.gate.factory import build_strategy
        from flightdeck.gate.keys import gate_keys
        from flightdeck.gate.settings import GateSettings

        self.requests.append(request)
        executor = FakeExecutor(live=by_agent(ok, fail))
        strategy = build_strategy(request.strategy, GateSettings(mode=Mode.REPLAY))
        keys = gate_keys(["a", "b"], ["clean"], seed=1, trials=16)  # 17 regressions must fit
        return asyncio.run(strategy.decide(executor, "baseline", "candidate", keys))

    def output(self, text: str) -> None:
        self.lines.append(text)


MUTANTS = """version = 1

[[change]]
id = "M16"
kind = "mutant"
subject = "refunds"
description = "lower competence"
expected_failure = "lower success"
prediction = "regression"
tier = 1

[change.overrides]
competence = 0.6
"""


def _mutant_repo(tmp_path: Path) -> Path:
    (tmp_path / "subjects" / "src").mkdir(parents=True)
    (tmp_path / "mutants").mkdir()
    (tmp_path / "mutants" / "mutants.toml").write_text(MUTANTS)
    return tmp_path


def test_run_mutants_writes_the_report_and_prints_json(tmp_path: Path) -> None:
    deps = MutantDepsFake(repo_root=_mutant_repo(tmp_path))
    assert run_mutants(["--mutants", "--tier", "1", "--json"], deps) == ExitCode.OK
    report = msgspec.json.decode(deps.lines[-1], type=GateReport)
    assert len(report.rows) == 3
    assert all(row.detected for row in report.rows)
    assert {row.scenario for row in report.rows} == {"weaker-model"}
    assert all(row.driving_trajectories for row in report.rows)
    assert report.command == "flightdeck gate --mutants --tier 1"
    assert (tmp_path / "results" / "mutants.json").exists()
    assert next(r.change.overrides for r in deps.requests) == (("competence", 0.6),)


def test_run_mutants_reports_bad_files_and_usage(tmp_path: Path) -> None:
    deps = MutantDepsFake(repo_root=tmp_path)
    assert run_mutants(["--mutants"], deps) == ExitCode.ERROR
    assert run_mutants(["--tier", "1"], deps) == ExitCode.USAGE
