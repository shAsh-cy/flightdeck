"""``flightdeck gate --mutants`` end to end: real worker subprocesses, a patched copy
of subjects/, a recorded baseline corpus, then ``flightdeck report`` on the result.

The change is a test-owned copy of the search-pagination mutant: it stops catalog
searches at the first page, which fails catalog tasks without any fault.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import msgspec
import pytest
from real_project import REPO, copy_subjects, make_repo, record_baseline

from flightdeck.cli.main import main
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.contracts.results import Decision, GateReport, Scenario, Strategy

MUTANTS = """version = 1

[[change]]
id = "M05"
kind = "mutant"
subject = "catalog"
description = "search reads only the first page"
expected_failure = "missing results on catalog tasks"
prediction = "regression"
tier = 1
patch = "patches/M05.patch"

[[change]]
id = "M16"
kind = "mutant"
subject = "refunds"
description = "lower competence"
expected_failure = "lower success"
prediction = "regression"
tier = 2

[change.overrides]
competence = 0.6
"""


@pytest.fixture
def mutant_repo(tmp_path: Path) -> Path:
    config = make_repo(tmp_path / "repo", tmp_path / "salt")
    root = config.parent
    copy_subjects(root)
    (root / "mutants" / "patches").mkdir(parents=True)
    (root / "mutants" / "mutants.toml").write_text(MUTANTS)
    shutil.copy(REPO / "mutants" / "patches" / "M05.patch", root / "mutants" / "patches" / "M05.patch")
    record_baseline(config, None, ["clean"], 1)
    local = root / ".flightdeck-local"
    (local / "calibration.json").write_text('{"seconds_per_trial": {"simulated": 0.05}}')
    return config


@pytest.mark.slow
def test_mutants_run_every_strategy_and_feed_the_report(
    mutant_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = mutant_repo.parent
    code = main(["--config", str(mutant_repo), "gate", "--mutants", "--tier", "1", "--json"])
    captured = capsys.readouterr()
    assert code == ExitCode.OK, captured.err
    summary = json.loads(captured.out)
    assert (summary["results"], summary["rows"]) == ("results/mutants.json", 3)
    assert captured.err.splitlines()[0].startswith("estimated duration: at most")

    report = msgspec.json.decode((root / "results" / "mutants.json").read_bytes(), type=GateReport)
    assert {row.strategy for row in report.rows} == set(Strategy)
    for row in report.rows:
        assert (row.id, row.decision, row.scenario) == (
            "M05",
            Decision.REGRESSION,
            "pagination-stopped-early",
        )
        assert row.driving_trajectories
        assert row.tokens > 0
        assert not row.masked
    candidates = root / "cassettes" / "mutants" / "M05"
    assert next(candidates.rglob("manifest.json")).is_file()
    assert not (root / "cassettes" / "mutants" / "M05-audit").exists()
    # The baseline corpus is never written by a candidate.
    assert len(list((root / "cassettes" / "sim").rglob("manifest.json"))) == 24

    # A second run resumes: every row is done, so no worker starts.
    assert main(["--config", str(mutant_repo), "gate", "--mutants", "--json"]) == ExitCode.OK
    assert "M05 fixed-n" not in capsys.readouterr().err

    assert main(["--config", str(mutant_repo), "report"]) == ExitCode.OK
    scenario_file = root / "site" / "data" / "scenarios" / "pagination-stopped-early.json"
    scenario = msgspec.json.decode(scenario_file.read_bytes(), type=Scenario)
    assert scenario.mutant == "M05"
    assert scenario.command.startswith("flightdeck diff cassettes/sim/catalog/")
    assert " cassettes/mutants/M05/catalog/" in scenario.command
    candidate_dir = root / scenario.command.split()[-1]
    assert (candidate_dir / "manifest.json").is_file()
