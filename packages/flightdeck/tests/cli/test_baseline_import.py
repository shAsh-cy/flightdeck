"""A fresh clone has no run store: the baseline is rebuilt from committed manifests."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from flightdeck.cli import compose
from flightdeck.contracts.errors import ConfigError
from flightdeck.runner.store import SqliteRunStore

REPO = Path(__file__).resolve().parents[4]


def _layout(tmp_path: Path, tasks: int) -> Path:
    """A project folder with the repository's config and a few recorded tasks."""
    shutil.copy(REPO / "flightdeck.toml", tmp_path / "flightdeck.toml")
    source = REPO / "cassettes" / "sim" / "refunds"
    for task_dir in sorted(source.iterdir())[:tasks]:
        shutil.copytree(task_dir, tmp_path / "cassettes" / "sim" / "refunds" / task_dir.name)
    return tmp_path / "flightdeck.toml"


@pytest.mark.slow
def test_the_baseline_is_rebuilt_from_manifests_once(tmp_path: Path) -> None:
    config_path = _layout(tmp_path, tasks=2)
    config = compose.load_config(config_path)
    run = compose.ensure_baseline(config, config_path)
    assert run.baseline
    again = compose.ensure_baseline(config, config_path)
    assert again.run_id == run.run_id, "a second call reuses the imported run"
    with SqliteRunStore(compose.Paths.of(config, config_path).run_store) as store:
        trials = store.trials(run.run_id)
    manifests = sorted((tmp_path / "cassettes" / "sim").glob("*/*/*/*/manifest.json"))
    assert len(trials) == len(manifests) > 0
    assert all(t.cassette is not None and t.cassette.startswith("sim/refunds/") for t in trials)


@pytest.mark.slow
def test_a_stale_baseline_run_is_imported_again(tmp_path: Path) -> None:
    config_path = _layout(tmp_path, tasks=1)
    config = compose.load_config(config_path)
    first = compose.ensure_baseline(config, config_path)
    # The corpus gains a task (pulled from another clone, say); the run store lags behind.
    task = sorted((REPO / "cassettes" / "sim" / "refunds").iterdir())[1]
    shutil.copytree(task, tmp_path / "cassettes" / "sim" / "refunds" / task.name)
    second = compose.ensure_baseline(config, config_path)
    assert second.seq > first.seq
    with SqliteRunStore(compose.Paths.of(config, config_path).run_store) as store:
        assert len(store.trials(second.run_id)) == 2 * len(store.trials(first.run_id))


def test_another_provider_needs_a_corpus_of_its_own(tmp_path: Path) -> None:
    config_path = _layout(tmp_path, tasks=1)
    config = compose.load_config(config_path)
    command = "flightdeck record --corpus local-qwen3.5-4b-q4_k_m --all --provider local"
    with pytest.raises(ConfigError, match=command):
        compose.ensure_baseline(config, config_path, "local")
    # The simulated corpus under the local model's name is still a simulated recording.
    shutil.copytree(tmp_path / "cassettes" / "sim", tmp_path / "cassettes" / "local-qwen3.5-4b-q4_k_m")
    with pytest.raises(ConfigError, match=f"recorded with provider simulated@.*{command}"):
        compose.ensure_baseline(config, config_path, "local")


def test_an_empty_corpus_cannot_be_a_baseline(tmp_path: Path) -> None:
    config_path = _layout(tmp_path, tasks=0)
    with pytest.raises(ConfigError, match="no recorded trajectories"):
        compose.ensure_baseline(compose.load_config(config_path), config_path)
