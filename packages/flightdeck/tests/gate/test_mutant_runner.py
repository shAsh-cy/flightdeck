"""The resumable mutant runner, with fake launchers and patchers."""

from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path

import msgspec
import pytest
from gate_fakes import FakeExecutor, by_agent, fail, ok

from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.results import Decision, GateReport, GateResult, MissDecision, MutantKind, Strategy
from flightdeck.gate.errors import MutantsFileError, WorkerError
from flightdeck.gate.factory import build_strategy
from flightdeck.gate.keys import gate_keys
from flightdeck.gate.mutant_runner import (
    MutantRunner,
    SubprocessWorker,
    SuiteHeader,
    WorkerRequest,
    estimate_duration,
    load_report,
    row_for,
)
from flightdeck.gate.mutants import Change, apply_patch
from flightdeck.gate.settings import GateSettings

HERE = Path(__file__).resolve().parent
HEADER = SuiteHeader(
    tier=1, simulated=True, alpha=0.05, beta=0.2, min_effect=0.2, budget_trials=400, command="make mutants"
)
# 32 keys: a candidate that always fails needs 17 straight regressions (q1 = 0.6).
KEYS = gate_keys(["a", "b"], ["clean"], seed=1, trials=16)


def change(id: str, kind: MutantKind = MutantKind.MUTANT, tier: int = 1, **extra) -> Change:
    prediction = "regression" if kind is MutantKind.MUTANT else "pass"
    return Change(
        id=id,
        kind=kind,
        subject="refunds",
        description=f"{id} description",
        expected_failure="x",
        prediction=prediction,
        tier=tier,
        patch=None,
        **extra,
    )


def gate_result(strategy: Strategy, candidate_fails: bool) -> GateResult:
    import asyncio

    executor = FakeExecutor(live=by_agent(ok, fail if candidate_fails else ok))
    settings = GateSettings(mode=Mode.REPLAY, simulated=True)
    return asyncio.run(build_strategy(strategy, settings).decide(executor, "baseline", "candidate", KEYS))


class FakeLauncher:
    """Mutants with 'M' ids regress; null changes do not. Can fail on one call."""

    def __init__(self, fail_on: int | None = None) -> None:
        self.requests: list[WorkerRequest] = []
        self.fail_on = fail_on

    def run(self, request: WorkerRequest) -> GateResult:
        self.requests.append(request)
        if self.fail_on is not None and len(self.requests) == self.fail_on:
            raise WorkerError("worker crashed")
        return gate_result(request.strategy, candidate_fails=request.change.id.startswith("M"))


def fake_patcher(created: list[Path]):
    def patch(change: Change, repo_root: Path) -> Path:
        subjects = repo_root.parent / f"work-{change.id}" / "subjects"
        subjects.mkdir(parents=True)
        created.append(subjects)
        return subjects

    return patch


def runner(
    tmp_path: Path, launcher, lines: list[str], header: SuiteHeader = HEADER, created=None
) -> MutantRunner:
    return MutantRunner(
        launcher=launcher,
        repo_root=tmp_path / "repo",
        results_path=tmp_path / "results" / "mutants.json",
        factory="fake:make",
        header=header,
        output=lines.append,
        patcher=fake_patcher([] if created is None else created),
    )


CHANGES = [change("M01"), change("M02"), change("N1", MutantKind.NULL), change("M09", tier=2)]
STRATEGIES = list(Strategy)


def test_runs_every_tier_one_change_and_strategy_and_writes_a_gate_report(tmp_path: Path) -> None:
    lines: list[str] = []
    created: list[Path] = []
    launcher = FakeLauncher()
    report = runner(tmp_path, launcher, lines, created=created).run(CHANGES, STRATEGIES)
    assert len(report.rows) == 9
    assert {r.id for r in report.rows} == {"M01", "M02", "N1"}
    on_disk = msgspec.json.decode((tmp_path / "results" / "mutants.json").read_bytes(), type=GateReport)
    assert on_disk == report
    by_strategy = {s.strategy: s for s in report.strategies}
    assert set(by_strategy) == set(Strategy)
    impact = by_strategy[Strategy.SEQUENTIAL_IMPACT]
    assert (impact.mutants_detected, impact.mutants_total, impact.false_alarms, impact.nulls_total) == (
        2,
        2,
        0,
        1,
    )
    # Each mutant is rejected after 10 regressions; the null change passes through the
    # no-regression test after 10 clean pairs, by which point both tasks were tried.
    assert impact.inconclusive == 0
    assert impact.median_tokens_per_decision == 170.0  # 17 candidate trials of 10 tokens per run
    assert all(not path.parent.exists() for path in created)
    assert lines[0].startswith("estimated duration: at most")
    assert lines[1].startswith("M01 fixed-n: regression")


def test_rerun_resumes_without_repeating_finished_runs(tmp_path: Path) -> None:
    lines: list[str] = []
    crashing = FakeLauncher(fail_on=5)
    with pytest.raises(WorkerError):
        runner(tmp_path, crashing, lines).run(CHANGES, STRATEGIES)
    partial = json.loads((tmp_path / "results" / "mutants.json").read_text())
    assert len(partial["rows"]) == 4
    resumed = FakeLauncher()
    report = runner(tmp_path, resumed, lines).run(CHANGES, STRATEGIES)
    assert len(report.rows) == 9
    assert next((r.change.id, r.strategy) for r in resumed.requests) == ("M02", Strategy.SEQUENTIAL)
    assert len(resumed.requests) == 5
    again = FakeLauncher()
    runner(tmp_path, again, lines).run(CHANGES, STRATEGIES)
    assert again.requests == []


def test_a_results_file_with_other_parameters_is_refused(tmp_path: Path) -> None:
    runner(tmp_path, FakeLauncher(), []).run(CHANGES[:1], [Strategy.SEQUENTIAL])
    other = dataclasses.replace(HEADER, alpha=0.01)
    with pytest.raises(MutantsFileError):
        runner(tmp_path, FakeLauncher(), [], header=other).run(CHANGES, STRATEGIES)


def test_a_corrupt_results_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "mutants.json"
    path.write_text("{not json")
    with pytest.raises(MutantsFileError):
        load_report(path, HEADER)


def test_tier_two_prints_an_estimate_before_running(tmp_path: Path) -> None:
    lines: list[str] = []
    tier2 = dataclasses.replace(HEADER, tier=2, simulated=False, command="make mutants-local")
    launcher = FakeLauncher()
    report = runner(tmp_path, launcher, lines, header=tier2).run(CHANGES, STRATEGIES)
    assert lines[0] == estimate_duration(12, tier2, 1.0)
    assert (
        lines[0]
        == "estimated duration: at most 1 h 20 min for 12 gate runs (400 trials each at 1 s per trial)"
    )
    assert len(report.rows) == 12


def test_row_fields_for_detected_missed_and_null_changes() -> None:
    regression = gate_result(Strategy.SEQUENTIAL, candidate_fails=True)
    unchanged = gate_result(Strategy.SEQUENTIAL, candidate_fails=False)
    hit = row_for(change("M01"), Strategy.SEQUENTIAL, regression)
    assert (hit.detected, hit.prediction_held, hit.miss_decision) == (True, True, MissDecision.NONE)
    assert hit.trials == regression.trials
    miss = row_for(change("M02"), Strategy.SEQUENTIAL, unchanged)
    assert (miss.detected, miss.prediction_held, miss.miss_decision) == (False, False, MissDecision.PENDING)
    assert miss.note == ""
    accepted = row_for(
        change("M03", miss_decision=MissDecision.ACCEPT, note="covered elsewhere"),
        Strategy.SEQUENTIAL,
        unchanged,
    )
    assert (accepted.miss_decision, accepted.note) == (MissDecision.ACCEPT, "covered elsewhere")
    null_ok = row_for(change("N1", MutantKind.NULL), Strategy.SEQUENTIAL, unchanged)
    assert (null_ok.detected, null_ok.miss_decision, null_ok.decision) == (
        False,
        MissDecision.NONE,
        Decision.PASS,
    )
    assert null_ok.prediction_held
    false_alarm = row_for(change("N2", MutantKind.NULL), Strategy.SEQUENTIAL, regression)
    assert (false_alarm.detected, false_alarm.miss_decision) == (True, MissDecision.PENDING)


def test_rows_carry_the_driving_trajectories_and_the_scenario() -> None:
    regression = gate_result(Strategy.SEQUENTIAL, candidate_fails=True)
    row = row_for(change("M05"), Strategy.SEQUENTIAL, regression, "pagination-stopped-early")
    assert row.scenario == "pagination-stopped-early"
    assert row.driving_trajectories == regression.driving_trajectories
    assert row.driving_trajectories
    assert row_for(change("M06"), Strategy.SEQUENTIAL, regression).scenario is None


def test_the_runner_names_the_scenario_of_each_change(tmp_path: Path) -> None:
    named = dataclasses.replace(runner(tmp_path, FakeLauncher(), []), scenarios={"M01": "duplicate-refund"})
    report = named.run(CHANGES[:2], [Strategy.FIXED_N])
    assert [(r.id, r.scenario) for r in report.rows] == [("M01", "duplicate-refund"), ("M02", None)]


PATCH = """\
diff --git a/subjects/src/flightdeck_subjects/__init__.py b/subjects/src/flightdeck_subjects/__init__.py
--- a/subjects/src/flightdeck_subjects/__init__.py
+++ b/subjects/src/flightdeck_subjects/__init__.py
@@ -1 +1 @@
-MARKER = "original"
+MARKER = "broken"
"""


@pytest.mark.slow
def test_subprocess_worker_imports_the_patched_subjects(tmp_path: Path, monkeypatch) -> None:
    package = tmp_path / "repo" / "subjects" / "src" / "flightdeck_subjects"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text('MARKER = "original"\n')
    patch = tmp_path / "M01.patch"
    patch.write_text(PATCH)
    monkeypatch.setenv("PYTHONPATH", str(HERE))
    broken = dataclasses.replace(change("M01"), patch=patch)
    subjects = apply_patch(broken, tmp_path / "repo")
    try:
        result = SubprocessWorker().run(
            WorkerRequest(broken, Strategy.SEQUENTIAL, subjects, "fake_worker_factory:make")
        )
    finally:
        shutil.rmtree(subjects.parent)
    assert result.decision is Decision.REGRESSION
    assert result.simulated
    unpatched = tmp_path / "repo" / "subjects"
    plain = SubprocessWorker().run(
        WorkerRequest(change("N1", MutantKind.NULL), Strategy.FIXED_N, unpatched, "fake_worker_factory:make")
    )
    assert plain.decision is Decision.PASS
    told = SubprocessWorker(extra_env={"FAKE_CANDIDATE": "fail"}).run(
        WorkerRequest(change("N1", MutantKind.NULL), Strategy.FIXED_N, unpatched, "fake_worker_factory:make")
    )
    assert told.decision is Decision.REGRESSION


@pytest.mark.slow
def test_subprocess_worker_failures_are_worker_errors(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PYTHONPATH", str(HERE))
    request = WorkerRequest(change("M01"), Strategy.SEQUENTIAL, tmp_path, "fake_worker_factory:explode")
    with pytest.raises(WorkerError, match="exit 3"):
        SubprocessWorker().run(request)
    echo = SubprocessWorker(python=shutil.which("echo") or "/bin/echo")
    with pytest.raises(WorkerError, match="bad worker output"):
        echo.run(request)


class MissesM02(FakeLauncher):
    def run(self, request: WorkerRequest) -> GateResult:
        self.requests.append(request)
        return gate_result(request.strategy, candidate_fails=request.change.id == "M01")


def test_a_resumed_run_reads_miss_decisions_again_without_rerunning(tmp_path: Path) -> None:
    lines: list[str] = []
    first = MissesM02()
    before = runner(tmp_path, first, lines).run([change("M01"), change("M02")], [Strategy.SEQUENTIAL])
    missed = next(r for r in before.rows if r.id == "M02")
    assert (missed.detected, missed.miss_decision) == (False, MissDecision.PENDING)

    decided = [change("M01"), change("M02", miss_decision=MissDecision.ACCEPT, note="below resolution")]
    again = MissesM02()
    after = runner(tmp_path, again, lines).run(decided, [Strategy.SEQUENTIAL])
    assert again.requests == [], "every row was done, so no gate run repeats"
    row = next(r for r in after.rows if r.id == "M02")
    assert (row.miss_decision, row.note) == (MissDecision.ACCEPT, "below resolution")
    hit = next(r for r in after.rows if r.id == "M01")
    assert hit.miss_decision is MissDecision.NONE, "a detected mutant needs no decision"
    assert {r.id: (r.trials, r.tokens, r.decision) for r in after.rows} == {
        r.id: (r.trials, r.tokens, r.decision) for r in before.rows
    }
    on_disk = msgspec.json.decode((tmp_path / "results" / "mutants.json").read_bytes(), type=GateReport)
    assert on_disk == after
