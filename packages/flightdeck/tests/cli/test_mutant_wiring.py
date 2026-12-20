"""The mutant worker factory and the report inputs, in process, on the fake project."""

from __future__ import annotations

import asyncio
import json

import pytest
from cli_project import Project

from flightdeck.cli import compose
from flightdeck.cli.main import main
from flightdeck.contracts.cassette import Verdict
from flightdeck.contracts.config import ProviderConfig
from flightdeck.contracts.errors import ConfigError
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.contracts.ports import TrialKey
from flightdeck.contracts.results import Strategy
from flightdeck.gate.worker import WorkerSpec
from flightdeck.runner.store import RunKind, SqliteRunStore

M16 = WorkerSpec(change="M16", strategy=Strategy.SEQUENTIAL_IMPACT, overrides={"competence": 0.6})


@pytest.fixture
def worker_env(project: Project, monkeypatch: pytest.MonkeyPatch) -> Project:
    monkeypatch.setenv(compose.CONFIG_ENV, str(project.config))
    monkeypatch.setenv(compose.PROVIDER_ENV, "simulated")
    monkeypatch.setenv(compose.WORKERS_ENV, "2")
    return project


def test_the_worker_needs_a_recorded_baseline(worker_env: Project) -> None:
    with pytest.raises(ConfigError, match="no baseline run"):
        compose.mutant_worker_factory(M16)


def test_the_worker_needs_its_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(compose.CONFIG_ENV, raising=False)
    with pytest.raises(ConfigError, match=compose.CONFIG_ENV):
        compose.mutant_worker_factory(M16)


def test_worker_serves_the_baseline_from_its_run_and_runs_the_candidate(
    worker_env: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    project = worker_env
    assert main(project.argv("record", "--corpus", "sim", "--all")) == ExitCode.OK
    capsys.readouterr()
    deps = compose.mutant_worker_factory(M16)
    executor = deps.executor
    assert (deps.baseline, deps.candidate, len(deps.keys)) == ("baseline", "candidate", 4 * 2 * 8)
    assert deps.settings.simulated
    key = deps.keys[0]
    base = executor.recorded("baseline", key)
    assert base is not None
    assert (base.tokens, base.agent[:5]) == (0, "loop@")
    missing = TrialKey(task="alpha-01", fault_plan="clean", seed=1, trial=99)
    assert executor.recorded("baseline", missing) is None
    errored = asyncio.run(executor.run("baseline", missing))
    assert errored.outcome.verdict is Verdict.ERRORED, "never a live baseline in the patched process"
    assert asyncio.run(executor.run("baseline", key)) == base
    assert not asyncio.run(executor.replay_clean("baseline", key))
    # The override changes the provider identity, so no recording proves the candidate clean.
    assert not asyncio.run(executor.replay_clean("candidate", key))
    candidate = asyncio.run(executor.run("candidate", key))
    assert candidate.agent.startswith(base.agent + "-o")
    assert project.calls.simulated[-1]["competence"] == 0.6
    assert deps.masking is not None
    asyncio.run(deps.masking.live.run_live("candidate", key))
    audits = project.stores[project.root / ".local" / "cassettes" / "mutant-audits"]
    assert all(path.startswith("M16-audit/") for path in audits.saved)
    assert audits.saved
    with SqliteRunStore(project.root / ".local" / "runs.sqlite") as store:
        gate_run = next(r for r in store.runs() if r.kind is RunKind.GATE)
    config = json.loads(gate_run.config_json)
    assert (config["change"], config["candidate_corpus"]) == ("M16", "mutants/M16")


def test_overrides_are_validated_like_the_configuration() -> None:
    chosen = ProviderConfig(kind="simulated", model="m")
    assert compose.overridden(chosen, {}) is chosen
    assert compose.overridden(chosen, {"competence": 0.6}).competence == 0.6
    with pytest.raises(ConfigError, match="unknown provider setting"):
        compose.overridden(chosen, {"temperature": 1})
    with pytest.raises(ConfigError, match="invalid provider overrides"):
        compose.overridden(chosen, {"competence": 2.0})


def test_candidate_identity_marks_configuration_changes() -> None:
    assert compose.candidate_identity("loop@abc", {}) == "loop@abc"
    marked = compose.candidate_identity("loop@abc", {"competence": 0.6})
    assert marked.startswith("loop@abc-o")
    assert marked != compose.candidate_identity("loop@abc", {"competence": 0.5})


def test_report_inputs_come_from_committed_files_only(project: Project) -> None:
    deps = compose.report_deps(project.config)
    assert deps.trial_rows() == []
    assert deps.label_corpus() == []
    spec = next(s for s in compose.CURATED if s.mutant == "M05")
    assert deps.scenario_roots(spec) is None
    (project.root / "cassettes" / "mutants" / "M05").mkdir(parents=True)
    assert deps.scenario_roots(spec) == (deps.baseline_root, project.root / "cassettes" / "mutants" / "M05")
    identical = next(s for s in compose.CURATED if s.mutant is None)
    assert deps.scenario_roots(identical) is None
    (project.root / "results").mkdir(exist_ok=True)
    fidelity = project.root / "results" / "replay-fidelity.json"
    body = {"replayed": 2, "matched": 1, "model_tokens": 0, "tool_side_effects": 0, "simulated": True}
    fidelity.write_text(json.dumps({**body, "mismatches": [], "command": "c"}))
    assert deps.scenario_roots(identical) is None, "a replay that missed proves nothing"
    fidelity.write_text(json.dumps({**body, "matched": 2, "mismatches": [], "command": "c"}))
    assert deps.scenario_roots(identical) == (deps.baseline_root, deps.baseline_root)
    bad = project.root / "results" / "experiments" / "E4a-x.jsonl"
    bad.parent.mkdir()
    bad.write_text("{}\n")
    with pytest.raises(ConfigError, match=r"E4a-x\.jsonl:1"):
        deps.trial_rows()


def test_report_statistics_are_bound_to_flightdeck_stats() -> None:
    stats = compose.report_stats(20261219)
    assert stats.wilson(5, 10).lo < 0.5 < stats.wilson(5, 10).hi
    assert stats.pass_hat_k([(2, 2), (1, 2)], 2).estimate == 0.5
    assert stats.pass_at_k([(2, 2), (0, 2)], 1).estimate == 0.5
    kept = stats.retention([(1, 2), (1, 2)], [(2, 2), (2, 2)], "tool-timeout")
    assert kept is not None
    assert kept.estimate == 0.5
