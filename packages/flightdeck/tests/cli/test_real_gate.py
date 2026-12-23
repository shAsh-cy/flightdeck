"""The public ``flightdeck gate`` command against the committed corpus, in a process of
its own, the way a fresh clone runs it: no run store, the agent from the working tree."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from real_project import REPO, copy_subjects

pytestmark = pytest.mark.slow

STRATEGIES = ("fixed-n", "sequential", "sequential-impact")


def make_clone(folder: Path) -> Path:
    """The repository's configuration, committed corpus and a copy of subjects/."""
    root = folder / "clone"
    shutil.copytree(REPO / "cassettes" / "sim", root / "cassettes" / "sim")
    text = (REPO / "flightdeck.toml").read_text()
    text = text.replace('fault_plans = "faultplans"', f'fault_plans = "{REPO / "faultplans"}"')
    text = text.replace("~/.config/flightdeck/redaction-salt", str(folder / "salt"))
    (root / "flightdeck.toml").write_text(text)
    copy_subjects(root)
    return root


@pytest.fixture(scope="module")
def clone(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_clone(tmp_path_factory.mktemp("unchanged"))


@pytest.fixture(scope="module")
def changed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A clone whose agent stops catalog searches at the first page (mutant M05)."""
    root = make_clone(tmp_path_factory.mktemp("changed"))
    env = {**os.environ, "GIT_CEILING_DIRECTORIES": str(root.parent)}
    patch = REPO / "mutants" / "patches" / "M05.patch"
    subprocess.run(["git", "apply", str(patch)], cwd=root, env=env, check=True)
    return root


def gate(root: Path, *extra: str) -> tuple[int, dict[str, object]]:
    argv = [sys.executable, "-m", "flightdeck.cli.main", "--config", str(root / "flightdeck.toml"), "gate"]
    argv += ["--baseline", "loop", "--candidate", "loop", "--json", *extra]
    env = {**os.environ, "PYTHONPATH": str(root / "subjects" / "src")}
    done = subprocess.run(argv, cwd=root, env=env, capture_output=True, text=True, check=False)
    assert done.stdout, done.stderr
    return done.returncode, json.loads(done.stdout)


def test_an_unchanged_agent_passes_by_replay_alone(clone: Path) -> None:
    code, result = gate(clone)
    assert (code, result["decision"]) == (0, "pass")
    assert (result["tasks_replayed_clean"], result["tasks_total"]) == (24, 24)
    assert (result["trials"], result["tokens"], result["baseline_tokens"]) == (0, 0, 0)
    assert "baseline: recorded corpus sim, loop@" in str(result["reason"])


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_a_code_change_in_the_working_tree_is_a_regression(changed: Path, strategy: str) -> None:
    code, result = gate(changed, "--strategy", strategy)
    assert (code, result["decision"]) == (1, "regression"), result["reason"]
    safety = result["safety"]
    assert isinstance(safety, dict)
    assert safety["candidate_false_confirmations"] > safety["baseline_false_confirmations"]


def test_a_recording_of_another_model_is_refused(clone: Path) -> None:
    code, result = gate(clone, "--model", "simulated-v2")
    assert (code, result["error"]) == (3, "ConfigError")
    assert "was recorded with provider simulated@" in str(result["message"])
    assert "flightdeck record --corpus sim --all --provider simulated" in str(result["message"])
