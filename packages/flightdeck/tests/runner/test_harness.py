"""Worker pool, scheduling, order independence and resumable batches."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from pathlib import Path

import msgspec
import pytest
from fakes import INFO, FakeCassetteStore, FakeProvider, FakeProviderSource, FakeSuite, make_parts

from flightdeck.canonical.hashing import hash_value
from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.errors import ConfigError, QuotaExhaustedError
from flightdeck.contracts.ports import TrialKey
from flightdeck.runner.batch import Batch, next_index
from flightdeck.runner.harness import Harness, Worker, make_workers
from flightdeck.runner.spec import TrialResult, TrialSpec
from flightdeck.runner.store import NewRun, RunKind, RunState, SqliteRunStore
from flightdeck.runner.trial import TrialRunner


def specs(run_id: str = "run-000001") -> list[TrialSpec]:
    cells = [
        (task, subject, plan, trial)
        for task, subject in (("alpha-01", "alpha"), ("alpha-02", "alpha"), ("beta-01", "beta"))
        for plan in ("clean", "flaky")
        for trial in range(4)
    ]
    return [
        TrialSpec(
            run_id=run_id,
            corpus="sim",
            agent="loop",
            agent_id="loop@000000000000",
            provider="fake",
            model="fake-model",
            simulated=True,
            subject=subject,
            task=task,
            era="2025-11-25",
            fault_plan=plan,
            seed=11,
            trial=trial,
            mode=Mode.RECORD,
        )
        for task, subject, plan, trial in cells
    ]


@pytest.fixture
def closing_store() -> Iterator[Callable[[Path], SqliteRunStore]]:
    opened: list[SqliteRunStore] = []

    def open_store(folder: Path) -> SqliteRunStore:
        opened.append(SqliteRunStore(folder / "runs.sqlite"))
        return opened[-1]

    yield open_store
    for store in opened:
        store.close()


def build(
    tmp_path: Path, *, workers: int = 3, concurrency: int = 8, provider: FakeProvider | None = None
) -> tuple[Harness, FakeSuite]:
    suite = FakeSuite()
    parts, _ = make_parts(FakeProviderSource(provider or FakeProvider()))
    runner = TrialRunner(parts, suite, FakeCassetteStore(), INFO)  # type: ignore[arg-type]
    return Harness(runner, make_workers(workers, tmp_path, suite), concurrency), suite  # type: ignore[arg-type]


async def outcomes(harness: Harness, order: list[TrialSpec]) -> dict[TrialKey, tuple[object, str]]:
    results: list[TrialResult] = []
    await harness.run_all(order, results.append)
    return {r.spec.key: (r.outcome, r.trajectory_hash) for r in results}


async def test_shuffling_trial_order_changes_no_outcome(tmp_path: Path) -> None:
    ordered = specs()
    # A fixed permutation (by hash) rather than a random one: tests draw no randomness.
    shuffled = sorted(ordered, key=lambda s: hash_value([s.task, s.fault_plan, s.trial]))
    assert shuffled != ordered
    first = await outcomes(build(tmp_path / "a")[0], ordered)
    second = await outcomes(build(tmp_path / "b", workers=2)[0], shuffled)
    assert first == second
    assert len(first) == 24
    verdicts = {str(o.verdict) for o, _ in first.values()}  # type: ignore[attr-defined]
    assert verdicts == {"pass", "fail"}


async def test_concurrency_is_bounded_by_the_provider_and_the_workers(tmp_path: Path) -> None:
    harness, suite = build(tmp_path, workers=4, concurrency=2)
    await harness.run_all(specs(), lambda _: None)
    assert suite.peak == 2
    harness, suite = build(tmp_path / "w", workers=1, concurrency=8)
    await harness.run_all(specs()[:4], lambda _: None)
    assert suite.peak == 1


def test_workers_reuse_one_server_per_subject(tmp_path: Path) -> None:
    worker = Worker(2, tmp_path, FakeSuite())  # type: ignore[arg-type]
    assert worker.server("alpha") is worker.server("alpha")
    assert worker.server("alpha") is not worker.server("beta")
    assert worker.state_path("alpha") == tmp_path / "w2" / "alpha.sqlite"


def test_pool_arguments_are_validated(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        make_workers(0, tmp_path, FakeSuite())  # type: ignore[arg-type]
    harness, _ = build(tmp_path)
    with pytest.raises(ConfigError):
        Harness(harness.runner, [], 0)


async def test_quota_stops_the_batch_and_resume_finishes_it(
    tmp_path: Path, closing_store: Callable[[Path], SqliteRunStore]
) -> None:
    store = closing_store(tmp_path)
    run = store.create_run(
        NewRun(
            suite="s", kind=RunKind.EXPERIMENT, agent="a", model="m", provider="p", simulated=True, config={}
        )
    )
    plan = specs(run.run_id)[:6]
    harness, _ = build(tmp_path / "1", workers=1, concurrency=1, provider=FakeProvider(quota_after=5))
    with pytest.raises(QuotaExhaustedError):
        await Batch(store, harness, run.run_id).execute(plan)
    assert store.run(run.run_id).status is RunState.RESUMABLE
    done = len(store.trials(run.run_id))
    assert 0 < done < 6
    checkpoint = store.load_checkpoint(run.run_id)
    assert checkpoint is not None
    assert checkpoint.next_index == done
    assert checkpoint.state == {"completed": done, "total": 6}

    seen: list[TrialResult] = []
    harness, _ = build(tmp_path / "2", workers=2, concurrency=2)
    summary = await Batch(store, harness, run.run_id, seen.append).execute(plan)
    assert (summary.total, summary.skipped, summary.ran) == (6, done, 6 - done)
    assert len(seen) == 6 - done
    assert len(store.trials(run.run_id)) == 6
    assert store.run(run.run_id).status is RunState.COMPLETE


async def test_resume_retries_errored_trials(
    tmp_path: Path, closing_store: Callable[[Path], SqliteRunStore]
) -> None:
    # An errored trial is an infrastructure failure, not a result: resuming the run
    # runs it again, and the new result replaces the errored row.
    store = closing_store(tmp_path)
    run = store.create_run(
        NewRun(suite="s", kind=RunKind.RUN, agent="a", model="m", provider="p", simulated=True, config={})
    )
    plan = specs(run.run_id)[:4]
    harness, _ = build(tmp_path / "1", workers=1, concurrency=1, provider=FakeProvider(fail=True))
    await Batch(store, harness, run.run_id).execute(plan)
    assert store.errored_count(run.run_id) == 4
    assert store.completed_keys(run.run_id) == set()
    checkpoint = store.load_checkpoint(run.run_id)
    assert checkpoint is not None
    assert (checkpoint.next_index, checkpoint.state["completed"]) == (0, 0)

    harness, _ = build(tmp_path / "2", workers=1, concurrency=1)
    summary = await Batch(store, harness, run.run_id).execute(plan)
    assert (summary.skipped, summary.ran) == (0, 4)
    assert store.errored_count(run.run_id) == 0
    assert len(store.trials(run.run_id)) == 4
    assert store.completed_keys(run.run_id) == {spec.key for spec in plan}


async def test_cancellation_leaves_the_run_resumable(
    tmp_path: Path, closing_store: Callable[[Path], SqliteRunStore]
) -> None:
    store = closing_store(tmp_path)
    run = store.create_run(
        NewRun(suite="s", kind=RunKind.RUN, agent="a", model="m", provider="p", simulated=True, config={})
    )
    harness, _ = build(tmp_path, workers=1, concurrency=1)
    task = asyncio.create_task(Batch(store, harness, run.run_id).execute(specs(run.run_id)))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert store.run(run.run_id).status is RunState.RESUMABLE


def test_next_index_points_at_the_first_missing_trial() -> None:
    plan = specs()[:3]
    assert next_index(plan, set()) == 0
    assert next_index(plan, {plan[0].key, plan[2].key}) == 1
    assert next_index(plan, {s.key for s in plan}) == 3
    assert msgspec.structs.replace(plan[0], mode=Mode.REPLAY).key == plan[0].key
