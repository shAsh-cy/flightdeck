"""``flightdeck report`` end to end on a small recorded corpus, with no fakes.

The report reads committed files only (cassettes/ and results/), never the run
store, so it must regenerate byte for byte from a copy of the same files.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import msgspec
import pytest
from real_project import make_repo, record_baseline

from flightdeck.cli.main import main
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.contracts.results import (
    Evidence,
    GateReport,
    LabelSet,
    OpenItems,
    PerfReport,
    ReliabilityReport,
    Scenario,
    ScenarioIndexEntry,
    SiteMeta,
    StatsValidation,
)

SITE_TYPES: dict[str, type] = {
    "meta.json": SiteMeta,
    "evidence.json": Evidence,
    "reliability.json": ReliabilityReport,
    "gate.json": GateReport,
    "labels.json": LabelSet,
    "stats.json": StatsValidation,
    "perf.json": PerfReport,
    "open-items.json": OpenItems,
    "scenarios/index.json": tuple[ScenarioIndexEntry, ...],
}


def flightdeck(config: Path, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, dict[str, object]]:
    code = main(["--config", str(config), *args, "--json"])
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


@pytest.fixture(scope="module")
def recorded(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A layout with a small corpus, its replay fidelity and one E4 results file,
    without the machine-local folder: what a fresh clone has."""
    work = tmp_path_factory.mktemp("report")
    config = make_repo(work / "repo", work / "salt")
    record_baseline(config, ["refunds-01", "catalog-01"], ["clean", "tool-rate_limit-30"], 2)
    assert main(["--config", str(config), "replay", "--corpus", "sim", "--all", "--json"]) == ExitCode.OK
    manifest = next((work / "repo" / "cassettes" / "sim").rglob("manifest.json"))
    outcome = json.loads(manifest.read_text())["outcome"]
    line = {
        "experiment": "E4a",
        "provider": "local",
        "model": "qwen",
        "simulated": False,
        "agent": "loop@x",
        "key": {"task": "refunds-01", "fault_plan": "clean", "seed": 1, "trial": 0},
        "outcome": outcome,
        "trajectory_hash": "h",
    }
    experiments = work / "repo" / "results" / "experiments"
    experiments.mkdir(parents=True)
    (experiments / "E4a-qwen.jsonl").write_text(json.dumps(line) + "\n")
    shutil.rmtree(work / "repo" / ".flightdeck-local")
    return work / "repo"


def site_files(root: Path) -> dict[str, bytes]:
    data = root / "site" / "data"
    files = {p.relative_to(data).as_posix(): p.read_bytes() for p in sorted(data.rglob("*.json"))}
    return files | {"README.md": (root / "README.md").read_bytes()}


@pytest.mark.slow
def test_report_writes_every_site_file_as_its_contract_type(
    recorded: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    shutil.copytree(recorded, repo)
    code = main(["--config", str(repo / "flightdeck.toml"), "report", "--readme"])
    assert code == ExitCode.OK
    files = site_files(repo)
    for name, kind in SITE_TYPES.items():
        msgspec.json.decode(files[name], type=kind)
    index = msgspec.json.decode(files["scenarios/index.json"], type=tuple[ScenarioIndexEntry, ...])
    # Replay fidelity is clean, so the identical-replay scenario is built; no mutant ran.
    assert [entry.id for entry in index] == ["identical-replay"]
    scenario = msgspec.json.decode(files["scenarios/identical-replay.json"], type=Scenario)
    assert scenario.command.startswith("flightdeck diff cassettes/sim/")
    assert scenario.candidate.tokens == 0
    reliability = msgspec.json.decode(files["reliability.json"], type=ReliabilityReport)
    providers = {(s.provider, s.fault_rate) for s in reliability.series}
    assert providers == {("simulated", 0.0), ("local", 0.0)}
    (cell,) = reliability.heatmap
    assert cell.fault_class == "tool:rate_limit"
    # Counted from the recorded faults, so it is known for every recorded trial.
    recorded_faults = [
        b'"operator":"rate_limit"' in path.read_bytes()
        for path in (repo / "cassettes" / "sim").rglob("tool-rate_limit-30/*/frames.jsonl")
    ]
    assert (cell.fired_trials, cell.n_trials) == (sum(recorded_faults), len(recorded_faults))
    labels = msgspec.json.decode(files["labels.json"], type=LabelSet)
    # Distinct trajectories only: two trials that took the same path are offered once.
    assert 0 < len(labels.items) <= 8
    meta = msgspec.json.decode(files["meta.json"], type=SiteMeta)
    assert meta.data_commit == ""
    assert b"RESULTS:BEGIN" in files["README.md"]


@pytest.mark.slow
def test_report_regenerates_byte_for_byte_from_a_copy(recorded: Path, tmp_path: Path) -> None:
    outputs = []
    for name in ("first", "second"):
        repo = tmp_path / name / "repo"
        shutil.copytree(recorded, repo)
        assert main(["--config", str(repo / "flightdeck.toml"), "report", "--readme"]) == ExitCode.OK
        outputs.append(site_files(repo))
    assert outputs[0] == outputs[1]
    assert len(outputs[0]) == len(SITE_TYPES) + 2


def test_data_commit_is_the_last_commit_that_changed_results(tmp_path: Path) -> None:
    from flightdeck.cli.compose import results_commit

    def git(*args: str) -> str:
        done = subprocess.run(
            ["git", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.strip()

    assert results_commit(tmp_path, tmp_path / "results") == ""
    git("init", "-q")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "test")
    (tmp_path / "results").mkdir()
    (tmp_path / "results" / "a.json").write_text("{}")
    git("add", "results")
    git("commit", "-q", "-m", "results")
    first = git("rev-parse", "HEAD")
    (tmp_path / "other.txt").write_text("x")
    git("add", "other.txt")
    git("commit", "-q", "-m", "other")
    assert results_commit(tmp_path, tmp_path / "results") == first
