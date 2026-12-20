"""Run store: run creation order, trials, I5 exclusions, checkpoints and retention."""

from __future__ import annotations

from pathlib import Path

import pytest

from flightdeck.contracts.cassette import FinalStatusValue, TrialOutcome, Verdict
from flightdeck.contracts.errors import ConfigError
from flightdeck.contracts.ports import TaskOutcomes, TrialKey
from flightdeck.runner.store import (
    Checkpoint,
    ModelSettings,
    NewRun,
    RunKind,
    RunState,
    SqliteRunStore,
    StoredTrial,
)

SIMULATED = ModelSettings(provider="simulated", provider_id="simulated@0123456789ab", model="m")


def _new(
    suite: str = "s",
    kind: RunKind = RunKind.RECORD,
    config: dict[str, object] | None = None,
    provider: str = "simulated",
    model: str = "m",
) -> NewRun:
    return NewRun(
        suite=suite,
        kind=kind,
        agent="loop@abc",
        model=model,
        provider=provider,
        simulated=True,
        config=config or {"experiment": "E1"},
    )


def _trial(run_id: str, task: str, verdict: Verdict, trial: int = 0, plan: str = "clean") -> StoredTrial:
    outcome = TrialOutcome(
        verdict=verdict,
        checker_passed=verdict is Verdict.PASS,
        final_status=FinalStatusValue.DONE,
        steps=3,
        tool_calls=1,
        prompt_tokens=10,
        completion_tokens=5,
        error="boom" if verdict is Verdict.ERRORED else None,
    )
    key = TrialKey(task=task, fault_plan=plan, seed=1, trial=trial)
    return StoredTrial(run_id=run_id, key=key, agent="loop@abc", outcome=outcome, trajectory_hash="h" * 64)


@pytest.fixture
def store(tmp_path: Path) -> SqliteRunStore:
    with SqliteRunStore(tmp_path / "runs.sqlite") as s:
        yield s


def test_runs_get_increasing_sequence_numbers(store: SqliteRunStore) -> None:
    first = store.create_run(_new())
    second = store.create_run(_new())
    assert (first.seq, second.seq) == (1, 2)
    assert first.run_id == "run-000001"
    assert first.status is RunState.RUNNING
    assert not first.baseline


def test_reopening_keeps_rows_and_schema_version(tmp_path: Path) -> None:
    path = tmp_path / "runs.sqlite"
    with SqliteRunStore(path) as s:
        s.create_run(_new())
    with SqliteRunStore(path) as s:
        assert [r.seq for r in s.runs()] == [1]
        assert s.create_run(_new()).seq == 2


def test_unknown_run_is_a_config_error(store: SqliteRunStore) -> None:
    with pytest.raises(ConfigError):
        store.run("run-999999")


def test_trial_round_trip_and_replacement(store: SqliteRunStore) -> None:
    run = store.create_run(_new())
    store.record_trial(_trial(run.run_id, "t1", Verdict.FAIL))
    store.record_trial(_trial(run.run_id, "t1", Verdict.PASS))
    [stored] = store.trials(run.run_id)
    assert stored.outcome.verdict is Verdict.PASS
    assert stored.outcome.steps == 3
    assert stored.cassette is None
    assert store.completed_keys(run.run_id) == {stored.key}


def test_errored_trials_are_stored_counted_and_excluded_from_statistics(store: SqliteRunStore) -> None:
    run = store.create_run(_new())
    store.record_trial(_trial(run.run_id, "t1", Verdict.PASS, trial=0))
    store.record_trial(_trial(run.run_id, "t1", Verdict.ERRORED, trial=1))
    store.record_trial(_trial(run.run_id, "t1", Verdict.DIVERGED, trial=2))
    store.record_trial(_trial(run.run_id, "t2", Verdict.FAIL, trial=0))
    assert len(store.trials(run.run_id)) == 4
    assert store.errored_count(run.run_id) == 1
    assert store.outcomes_per_task(run.run_id) == [
        TaskOutcomes(task="t1", passes=1, trials=1),
        TaskOutcomes(task="t2", passes=0, trials=1),
    ]
    assert store.completed_per_task(run.run_id) == {"t1": 1, "t2": 1}
    assert {k.trial for k in store.completed_keys(run.run_id) if k.task == "t1"} == {0, 2}, (
        "resume retries errored trials only"
    )
    errored = TrialKey(task="t1", fault_plan="clean", seed=1, trial=1)
    assert store.recorded("loop@abc", errored, SIMULATED) is None


def test_outcomes_can_be_restricted_to_fault_plans(store: SqliteRunStore) -> None:
    run = store.create_run(_new())
    store.record_trial(_trial(run.run_id, "t1", Verdict.PASS, plan="clean"))
    store.record_trial(_trial(run.run_id, "t1", Verdict.FAIL, plan="mixed-30"))
    assert store.outcomes_per_task(run.run_id, ("mixed-30",)) == [TaskOutcomes(task="t1", passes=0, trials=1)]


def test_recorded_returns_the_latest_run(store: SqliteRunStore) -> None:
    old = store.create_run(_new())
    new = store.create_run(_new())
    store.record_trial(_trial(new.run_id, "t1", Verdict.PASS))
    store.record_trial(_trial(old.run_id, "t1", Verdict.FAIL))
    key = TrialKey(task="t1", fault_plan="clean", seed=1, trial=0)
    found = store.recorded("loop@abc", key, SIMULATED)
    assert found is not None
    assert found.run_id == new.run_id
    assert store.recorded("other", key, SIMULATED) is None


@pytest.mark.parametrize(
    ("provider", "model", "found"),
    [
        ("simulated", "m", True),
        ("simulated@0123456789ab", "m", True),
        ("simulated@ffffffffffff", "m", False),
        ("local", "m", False),
        ("simulated", "other-model", False),
    ],
)
def test_recorded_outcomes_come_only_from_runs_with_the_same_model_settings(
    store: SqliteRunStore, provider: str, model: str, *, found: bool
) -> None:
    # A gate run with --provider local must not pair the simulated model's stored
    # baseline outcomes with the local model's candidate outcomes. A run that stored
    # only the provider's name matches on the name; one that stored its identity
    # (an imported baseline) must match the identity.
    run = store.create_run(_new(provider=provider, model=model))
    store.record_trial(_trial(run.run_id, "t1", Verdict.PASS))
    key = TrialKey(task="t1", fault_plan="clean", seed=1, trial=0)
    assert (store.recorded("loop@abc", key, SIMULATED) is not None) is found


def test_status_baseline_and_resume_lookup(store: SqliteRunStore) -> None:
    cfg: dict[str, object] = {"experiment": "E4a", "provider": "local"}
    run = store.create_run(_new(kind=RunKind.EXPERIMENT, config=cfg))
    assert store.find_resumable("s", RunKind.EXPERIMENT, cfg) == run
    assert store.find_resumable("s", RunKind.EXPERIMENT, {"experiment": "E4b"}) is None
    store.set_status(run.run_id, RunState.COMPLETE)
    assert store.find_resumable("s", RunKind.EXPERIMENT, cfg) is None
    store.mark_baseline(run.run_id)
    assert store.run(run.run_id).baseline


def test_checkpoints_round_trip(store: SqliteRunStore) -> None:
    run = store.create_run(_new())
    assert store.load_checkpoint(run.run_id) is None
    store.save_checkpoint(run.run_id, Checkpoint(next_index=5, state={"completed": 5}))
    store.save_checkpoint(run.run_id, Checkpoint(next_index=7, state={"completed": 7}))
    assert store.load_checkpoint(run.run_id) == Checkpoint(next_index=7, state={"completed": 7})


def test_gc_keeps_last_runs_per_suite_and_every_baseline(store: SqliteRunStore) -> None:
    runs_a = [store.create_run(_new("a")) for _ in range(5)]
    runs_b = [store.create_run(_new("b")) for _ in range(2)]
    store.mark_baseline(runs_a[0].run_id)
    for run in [*runs_a, *runs_b]:
        store.record_trial(_trial(run.run_id, "t1", Verdict.PASS, trial=0))
        store.record_trial(_trial(run.run_id, "t1", Verdict.ERRORED, trial=1))
    store.save_checkpoint(runs_a[1].run_id, Checkpoint(next_index=1, state={}))

    result = store.gc(keep_runs_per_suite=2)

    kept = {r.run_id for r in store.runs()}
    assert kept == {runs_a[0].run_id, runs_a[3].run_id, runs_a[4].run_id, *(r.run_id for r in runs_b)}
    assert (result.runs_deleted, result.trials_deleted) == (2, 4)
    assert store.trials(runs_a[1].run_id) == []
    assert store.load_checkpoint(runs_a[1].run_id) is None
    assert len(store.trials(runs_a[0].run_id)) == 2


def test_gc_with_nothing_to_delete(store: SqliteRunStore) -> None:
    store.create_run(_new())
    assert store.gc(keep_runs_per_suite=20).runs_deleted == 0


def test_gc_rejects_zero_retention(store: SqliteRunStore) -> None:
    with pytest.raises(ConfigError):
        store.gc(keep_runs_per_suite=0)


def _delete_everything_then_fail(store: SqliteRunStore) -> None:
    with store._tx() as db:
        db.execute("DELETE FROM runs")
        raise RuntimeError("abort")


def test_failed_transaction_rolls_back(store: SqliteRunStore) -> None:
    store.create_run(_new())
    with pytest.raises(RuntimeError):
        _delete_everything_then_fail(store)
    assert len(store.runs()) == 1
