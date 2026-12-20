"""A batch of trials inside one stored run: skip what is done, store as results arrive,
checkpoint after every trial, and leave the run resumable when stopped."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence

import msgspec

from flightdeck.contracts.cassette import Verdict
from flightdeck.contracts.errors import QuotaExhaustedError
from flightdeck.contracts.ports import TrialKey
from flightdeck.runner.harness import Harness
from flightdeck.runner.spec import TrialResult, TrialSpec
from flightdeck.runner.store import Checkpoint, RunState, SqliteRunStore, StoredTrial


class BatchSummary(msgspec.Struct, frozen=True, kw_only=True):
    total: int
    skipped: int
    """Trials already stored by an earlier, interrupted attempt."""
    ran: int


def stored_trial(run_id: str, result: TrialResult) -> StoredTrial:
    return StoredTrial(
        run_id=run_id,
        key=result.spec.key,
        agent=result.spec.agent_id,
        outcome=result.outcome,
        trajectory_hash=result.trajectory_hash,
        cassette=result.cassette,
    )


def next_index(specs: Sequence[TrialSpec], done: set[TrialKey]) -> int:
    """Index of the first trial, in plan order, that has no stored result."""
    return next((i for i, spec in enumerate(specs) if spec.key not in done), len(specs))


class Batch:
    __slots__ = ("_harness", "_on_result", "_run_id", "_store")

    def __init__(
        self,
        store: SqliteRunStore,
        harness: Harness,
        run_id: str,
        on_result: Callable[[TrialResult], None] | None = None,
    ) -> None:
        self._store = store
        self._harness = harness
        self._run_id = run_id
        self._on_result = on_result

    async def execute(self, specs: Sequence[TrialSpec]) -> BatchSummary:
        """Run the specs without a stored result; errored trials count as not done, so a
        resumed run retries them. Raises QuotaExhaustedError (and lets cancellation
        through) after marking the run resumable."""
        done = self._store.completed_keys(self._run_id)
        pending = [spec for spec in specs if spec.key not in done]

        def sink(result: TrialResult) -> None:
            with self._store.transaction():
                self._store.record_trial(stored_trial(self._run_id, result))
                if result.outcome.verdict is not Verdict.ERRORED:
                    done.add(result.spec.key)
                self._checkpoint(specs, done)
            if self._on_result is not None:
                self._on_result(result)

        try:
            await self._harness.run_all(pending, sink)
        except (QuotaExhaustedError, asyncio.CancelledError):
            self._checkpoint(specs, done)
            self._store.set_status(self._run_id, RunState.RESUMABLE)
            raise
        self._store.set_status(self._run_id, RunState.COMPLETE)
        return BatchSummary(total=len(specs), skipped=len(specs) - len(pending), ran=len(pending))

    def _checkpoint(self, specs: Sequence[TrialSpec], done: set[TrialKey]) -> None:
        state: dict[str, object] = {"completed": len(done), "total": len(specs)}
        self._store.save_checkpoint(self._run_id, Checkpoint(next_index=next_index(specs, done), state=state))


__all__ = ["Batch", "BatchSummary", "next_index", "stored_trial"]
