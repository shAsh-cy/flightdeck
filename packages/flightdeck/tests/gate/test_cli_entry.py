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
from flightdeck.contracts.ports import TrialKey, TrialRecord
from flightdeck.contracts.results import Decision, GateReport, GateResult, Strategy
from flightdeck.gate.cli_entry import EXIT_FOR, Comparison, run_gate, run_mutants
from flightdeck.gate.content_key import SuiteInputs, Tree
from flightdeck.gate.mutant_runner import TrialRequest, WorkerRequest
from flightdeck.gate.mutants import Change
from flightdeck.gate.scenario_trials import ScenarioTrial


@dataclass
class Deps:
    executor_: FakeExecutor
    config: GateConfig = field(default_factory=GateConfig)
    simulated: bool = True
    lines: list[str] = field(default_factory=list)
    modes: list[Mode] = field(default_factory=list)

    def comparison(self, mode: Mode, baseline: str, candidate: str) -> Comparison:
        self.modes.append(mode)
        return Comparison(
            executor=self.executor_, baseline=baseline, candidate=candidate, source="baseline: fake"
        )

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
    assert result.reason.endswith("; baseline: fake")
    assert deps.modes == [Mode.REPLAY]


@pytest.mark.parametrize(
    ("args", "code", "kind"),
    [
        ([*BASE_ARGS, "--mode", "explore", "--json"], ExitCode.ERROR, "ForbiddenModeError"),
        ([*BASE_ARGS, "--strategy", "nope", "--json"], ExitCode.USAGE, "UsageError"),
    ],
)
def test_json_errors_are_json_documents(args: list[str], code: ExitCode, kind: str) -> None:
    deps = Deps(FakeExecutor(live=by_agent(ok, ok)))
    assert run_gate(args, deps) == code
    [line] = deps.lines
    document = msgspec.json.decode(line, type=dict[str, str])
    assert document["error"] == kind
    assert document["message"]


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
    discarded: list[str] = field(default_factory=list)
    recorded: list[TrialRequest] = field(default_factory=list)
    trials: list[ScenarioTrial] = field(default_factory=list)
    tokens: int = 10

    @property
    def inputs(self) -> SuiteInputs:
        return SuiteInputs(
            trees={"subjects": Tree(self.repo_root / "subjects" / "src")}, files={}, settings={}
        )

    def discard(self, changes: Sequence[Change]) -> None:
        self.discarded += [change.id for change in changes]

    def scenario_trials(self) -> list[ScenarioTrial]:
        return self.trials

    def record(self, request: TrialRequest) -> TrialRecord:
        self.recorded.append(request)
        return TrialRecord(
            key=request.key, agent="candidate", outcome=fail(), trajectory_hash="a" * 64, tokens=1
        )

    @property
    def launcher(self) -> MutantDepsFake:
        return self

    def run(self, request: WorkerRequest) -> GateResult:
        import asyncio

        from flightdeck.gate.factory import build_strategy
        from flightdeck.gate.keys import gate_keys
        from flightdeck.gate.settings import GateSettings

        self.requests.append(request)
        regresses = request.change.id.startswith("M")
        executor = FakeExecutor(live=by_agent(ok, fail if regresses else ok), tokens=self.tokens)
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
    (tmp_path / "subjects" / "src" / "agent.py").write_text("RETRIES = 2\n")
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


def suite(count: int) -> str:
    """``count`` mutants and two null changes."""
    ids = [*(f"M{n:02d}" for n in range(1, count + 1)), "N1", "N2"]
    entry = """
[[change]]
id = "{id}"
kind = "{kind}"
subject = "refunds"
description = "d"
expected_failure = "f"
prediction = "regression"
tier = 1
"""
    kinds = {"M": "mutant", "N": "null"}
    return "version = 1\n" + "".join(entry.format(id=i, kind=kinds[i[0]]) for i in ids)


def test_a_source_change_reruns_the_suite_and_a_note_does_not(tmp_path: Path) -> None:
    repo = _mutant_repo(tmp_path)
    assert run_mutants(["--mutants"], MutantDepsFake(repo_root=repo)) == ExitCode.OK
    noted = MUTANTS.replace("tier = 1\n", 'tier = 1\nnote = "why"\n')
    (repo / "mutants" / "mutants.toml").write_text(noted)
    again = MutantDepsFake(repo_root=repo)
    assert run_mutants(["--mutants"], again) == ExitCode.OK
    assert (again.requests, again.discarded) == ([], [])
    report = msgspec.json.decode((repo / "results" / "mutants.json").read_bytes(), type=GateReport)
    assert {row.note for row in report.rows} == {"why"}

    (repo / "subjects" / "src" / "agent.py").write_text("RETRIES = 3\n")
    changed = MutantDepsFake(repo_root=repo)
    assert run_mutants(["--mutants"], changed) == ExitCode.OK
    assert (len(changed.requests), changed.discarded) == (3, ["M16"])
    fresh = MutantDepsFake(repo_root=repo)
    assert run_mutants(["--mutants", "--fresh", "--jobs", "2"], fresh) == ExitCode.OK
    assert len(fresh.requests) == 3


KEY = TrialKey(task="refunds-07", fault_plan="tool-timeout_after_commit-30", seed=1, trial=0)


def test_scenario_trials_are_recorded_after_the_rows_when_missing(tmp_path: Path) -> None:
    repo = _mutant_repo(tmp_path)
    present = ScenarioTrial(scenario="other", change="M16", key=KEY, recorded=True)
    missing = ScenarioTrial(scenario="weaker-model", change="M16", key=KEY, recorded=False)
    deps = MutantDepsFake(repo_root=repo, trials=[present, missing])
    assert run_mutants(["--mutants"], deps) == ExitCode.OK
    assert [(r.change.id, r.key) for r in deps.recorded] == [("M16", KEY)]
    expected = "M16 refunds-07 tool-timeout_after_commit-30 trial 0: fail, recorded for scenario weaker-model"
    assert deps.lines[-1] == expected
    real_model = MutantDepsFake(repo_root=repo, trials=[missing])
    assert run_mutants(["--mutants", "--tier", "2", "--out", "results/tier2.json"], real_model) == ExitCode.OK
    assert real_model.recorded == [], "scenarios show the Tier 1 recordings"
    only = MutantDepsFake(repo_root=repo, trials=[present, missing])
    assert run_mutants(["--mutants", "--record-scenarios"], only) == ExitCode.OK
    assert (len(only.recorded), only.requests) == (2, [])
    unknown = MutantDepsFake(
        repo_root=repo, trials=[ScenarioTrial(scenario="s", change="M99", key=KEY, recorded=False)]
    )
    assert run_mutants(["--mutants", "--record-scenarios"], unknown) == ExitCode.ERROR
    assert "scenario s needs change M99" in unknown.lines[-1]


def test_a_sample_is_compared_with_the_committed_rows(tmp_path: Path) -> None:
    repo = _mutant_repo(tmp_path)
    (repo / "mutants" / "mutants.toml").write_text(suite(5))
    args = ["--mutants", "--sample", "7", "--out", "scratch/sample.json"]
    empty = MutantDepsFake(repo_root=repo)
    assert run_mutants(args, empty) == ExitCode.ERROR
    assert "no results at results/mutants.json" in empty.lines[-1]
    assert run_mutants(["--mutants"], MutantDepsFake(repo_root=repo)) == ExitCode.OK
    committed = (repo / "results" / "mutants.json").read_bytes()

    same = MutantDepsFake(repo_root=repo)
    assert run_mutants(args, same) == ExitCode.OK
    ran = {(r.change.id, r.strategy) for r in same.requests}
    assert len(ran) == len(same.requests) == 4 * 3
    assert sorted(i[0] for i in {i for i, _ in ran}) == ["M", "M", "M", "N"]
    assert same.lines[-1] == "12 rows run again, 0 differences"
    assert not any(line.startswith("note:") for line in same.lines)

    dearer = MutantDepsFake(repo_root=repo, tokens=11)
    assert run_mutants(args, dearer) == ExitCode.FOUND_PROBLEMS
    assert any(line.startswith("differs: N") and "tokens is" in line for line in dearer.lines)
    (repo / "subjects" / "src" / "agent.py").write_text("RETRIES = 3\n")
    stale = MutantDepsFake(repo_root=repo)
    assert run_mutants(args, stale) == ExitCode.OK
    assert "note: results/mutants.json was measured on other inputs than this tree" in stale.lines
    assert (repo / "results" / "mutants.json").read_bytes() == committed, "the sample never writes it"


@pytest.mark.parametrize("args", [["--jobs", "0"], ["--jobs", "x"], ["--fresh", "--sample", "1"]])
def test_bad_suite_options_are_usage_errors(tmp_path: Path, args: list[str]) -> None:
    deps = MutantDepsFake(repo_root=_mutant_repo(tmp_path))
    assert run_mutants(["--mutants", *args], deps) == ExitCode.USAGE


def test_run_mutants_reports_bad_files_and_usage(tmp_path: Path) -> None:
    deps = MutantDepsFake(repo_root=tmp_path)
    assert run_mutants(["--mutants"], deps) == ExitCode.ERROR
    assert run_mutants(["--tier", "1"], deps) == ExitCode.USAGE
