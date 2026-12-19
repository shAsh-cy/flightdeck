"""The worker pool: N workers, each with its own state files and long-lived tool servers.

A tool server is constructed once per (worker, subject) and bound to that worker's
state file; the runner reseeds the file before every trial (docs/ADR/0009). Trials
are scheduled with asyncio, bounded by the provider's configured concurrency and by
the number of workers. Hosted providers are further bounded by the quota ledger
inside the provider adapter: a QuotaExhaustedError stops the whole batch.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from pathlib import Path

from flightdeck.contracts.errors import ConfigError, QuotaExhaustedError
from flightdeck.contracts.ports import Suite
from flightdeck.runner.spec import TrialResult, TrialSpec
from flightdeck.runner.trial import TrialRunner


class Worker:
    """State files under ``root/w<index>/`` and one tool server per subject."""

    __slots__ = ("_root", "_servers", "_suite", "index")

    def __init__(self, index: int, root: Path, suite: Suite) -> None:
        self.index = index
        self._root = root / f"w{index}"
        self._suite = suite
        self._servers: dict[str, object] = {}

    def state_path(self, subject: str) -> Path:
        return self._root / f"{subject}.sqlite"

    def server(self, subject: str) -> object:
        """The worker's tool server for ``subject``, built on first use and then reused:
        it opens its state file on every request, so reseeding needs no restart."""
        server = self._servers.get(subject)
        if server is None:
            self.state_path(subject).parent.mkdir(parents=True, exist_ok=True)
            server = self._suite.tool_server(subject, self.state_path(subject))
            self._servers[subject] = server
        return server


def make_workers(count: int, root: Path, suite: Suite) -> list[Worker]:
    if count < 1:
        raise ConfigError("at least one worker is needed")
    return [Worker(index, root, suite) for index in range(count)]


class Harness:
    """Runs trials on a pool of workers, at most ``concurrency`` at a time."""

    def __init__(self, runner: TrialRunner, workers: Sequence[Worker], concurrency: int) -> None:
        if concurrency < 1:
            raise ConfigError("provider concurrency must be at least 1")
        self._runner = runner
        self._free: asyncio.Queue[Worker] = asyncio.Queue()
        for worker in workers:
            self._free.put_nowait(worker)
        self._slots = asyncio.Semaphore(concurrency)

    @property
    def runner(self) -> TrialRunner:
        return self._runner

    async def run_one(self, spec: TrialSpec, runner: TrialRunner | None = None) -> TrialResult:
        """Run one trial on the next free worker. ``runner`` overrides the default, for a
        gate that runs a candidate agent beside the baseline on the same pool."""
        async with self._slots:
            worker = await self._free.get()
            try:
                return await (runner or self._runner).run(spec, worker)
            finally:
                self._free.put_nowait(worker)

    async def run_all(self, specs: Sequence[TrialSpec], sink: Callable[[TrialResult], None]) -> None:
        """Run every spec, handing each result to ``sink`` as it completes.

        A QuotaExhaustedError cancels the trials still running (their results are not
        stored, so a resumed run repeats them) and is raised as itself.
        """
        try:
            async with asyncio.TaskGroup() as group:
                for spec in specs:
                    group.create_task(self._run_into(spec, sink))
        except* QuotaExhaustedError as stopped:
            raise stopped.exceptions[0] from None

    async def _run_into(self, spec: TrialSpec, sink: Callable[[TrialResult], None]) -> None:
        sink(await self.run_one(spec))


__all__ = ["Harness", "Worker", "make_workers"]
