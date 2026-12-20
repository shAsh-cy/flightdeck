"""The run store: runs, trials, baselines and checkpoints in one SQLite file.

The schema is the contract in ``flightdeck/contracts/runstore.sql``. Every query
that feeds statistics excludes ``errored`` trials (I5) and ``diverged`` ones,
which are replay results rather than agent outcomes; both stay stored and
counted.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from enum import StrEnum
from importlib import resources
from pathlib import Path
from types import TracebackType
from typing import Final, Self

import msgspec

from flightdeck.canonical.json import canonical
from flightdeck.contracts.cassette import FinalStatusValue, TrialOutcome, Verdict
from flightdeck.contracts.errors import ConfigError
from flightdeck.contracts.ports import TaskOutcomes, TrialKey

SCHEMA_VERSION: Final[int] = 1
_STATISTICAL_VERDICTS: Final = (Verdict.PASS.value, Verdict.FAIL.value)
_TRIAL_FIELDS: Final = (
    "run_id", "task", "fault_plan", "seed", "trial", "agent", "verdict", "checker_passed",
    "final_status", "false_confirmation", "duplicate_side_effect", "policy_violation", "steps",
    "tool_calls", "prompt_tokens", "completion_tokens", "trajectory_hash", "cassette", "error",
)  # fmt: skip
_TRIAL_COLUMNS: Final = ", ".join(_TRIAL_FIELDS)
_TRIAL_COLUMNS_T: Final = ", ".join(f"t.{name}" for name in _TRIAL_FIELDS)


class RunKind(StrEnum):
    RECORD = "record"
    RUN = "run"
    GATE = "gate"
    EXPERIMENT = "experiment"


class RunState(StrEnum):
    RUNNING = "running"
    COMPLETE = "complete"
    RESUMABLE = "resumable"
    FAILED = "failed"


class NewRun(msgspec.Struct, frozen=True, kw_only=True):
    suite: str
    kind: RunKind
    agent: str
    model: str
    provider: str
    simulated: bool
    config: dict[str, object]
    """What identifies the run for resume: experiment, provider, model and so on."""


class RunRow(msgspec.Struct, frozen=True, kw_only=True):
    run_id: str
    seq: int
    suite: str
    kind: RunKind
    agent: str
    model: str
    provider: str
    simulated: bool
    baseline: bool
    status: RunState
    config_json: str


class StoredTrial(msgspec.Struct, frozen=True, kw_only=True):
    run_id: str
    key: TrialKey
    agent: str
    outcome: TrialOutcome
    trajectory_hash: str
    cassette: str | None = None


class ModelSettings(msgspec.Struct, frozen=True, kw_only=True):
    """Which model produced a stored outcome: what recorded() must match."""

    provider: str
    """Provider name from flightdeck.toml, as runs created by the CLI store it."""
    provider_id: str
    """Name and settings digest (runner.identity.provider_identity), as a run imported
    from manifests stores it."""
    model: str


class Checkpoint(msgspec.Struct, frozen=True, kw_only=True):
    next_index: int
    state: dict[str, object]


class GcResult(msgspec.Struct, frozen=True, kw_only=True):
    runs_deleted: int
    trials_deleted: int


def _schema() -> str:
    return resources.files("flightdeck.contracts").joinpath("runstore.sql").read_text(encoding="utf-8")


def config_text(config: dict[str, object]) -> str:
    """The stored form of a run configuration. Canonical, so equal configs compare equal."""
    return canonical(config).decode("utf-8")


class SqliteRunStore:
    """One connection, used from the event loop's thread only."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Autocommit mode: transactions are explicit (see _tx), and VACUUM needs it.
        self._db = sqlite3.connect(path, isolation_level=None)
        self._db.executescript(_schema())
        # WAL with NORMAL sync cannot corrupt the file; a power cut may lose the last
        # trials, which a resumed run repeats. FULL costs a disk flush per trial.
        self._db.execute("PRAGMA synchronous = NORMAL")
        if self._db.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == 0:
            self._db.execute("INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,))

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()

    def close(self) -> None:
        self._db.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Group several writes (a trial and its checkpoint) into one commit."""
        with self._tx():
            yield

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield self._db
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")

    # ------------------------------------------------------------ runs

    def create_run(self, new: NewRun) -> RunRow:
        """Insert a run. ``seq`` is one more than the largest so far: creation order
        comes from the sequence, never from a clock."""
        with self._tx() as db:
            seq = int(db.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM runs").fetchone()[0])
            run_id = f"run-{seq:06d}"
            db.execute(
                "INSERT INTO runs (run_id, seq, suite, kind, agent, model, provider, simulated, "
                "baseline, status, config_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 'running', ?)",
                (run_id, seq, new.suite, new.kind.value, new.agent, new.model, new.provider,
                 int(new.simulated), config_text(new.config)),
            )  # fmt: skip
        return self.run(run_id)

    def run(self, run_id: str) -> RunRow:
        row = self._db.execute(
            "SELECT run_id, seq, suite, kind, agent, model, provider, simulated, baseline, status, "
            "config_json FROM runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            raise ConfigError(f"no run {run_id!r} in the run store")
        return _run_row(row)

    def runs(self) -> list[RunRow]:
        rows = self._db.execute(
            "SELECT run_id, seq, suite, kind, agent, model, provider, simulated, baseline, status, "
            "config_json FROM runs ORDER BY seq"
        ).fetchall()
        return [_run_row(row) for row in rows]

    def set_status(self, run_id: str, status: RunState) -> None:
        self._db.execute("UPDATE runs SET status = ? WHERE run_id = ?", (status.value, run_id))

    def mark_baseline(self, run_id: str) -> None:
        self._db.execute("UPDATE runs SET baseline = 1 WHERE run_id = ?", (run_id,))

    def find_resumable(self, suite: str, kind: RunKind, config: dict[str, object]) -> RunRow | None:
        """The latest unfinished run with exactly this configuration, if any."""
        row = self._db.execute(
            "SELECT run_id FROM runs WHERE suite = ? AND kind = ? AND config_json = ? "
            "AND status IN ('running', 'resumable') ORDER BY seq DESC LIMIT 1",
            (suite, kind.value, config_text(config)),
        ).fetchone()
        return None if row is None else self.run(str(row[0]))

    # ------------------------------------------------------------ trials

    def record_trial(self, trial: StoredTrial) -> None:
        """Store one trial. A trial rerun on resume replaces its earlier row."""
        o, k = trial.outcome, trial.key
        self._db.execute(
            f"INSERT OR REPLACE INTO trials ({_TRIAL_COLUMNS}) "  # noqa: S608 - constant column list
            f"VALUES ({', '.join('?' * len(_TRIAL_FIELDS))})",
            (trial.run_id, k.task, k.fault_plan, k.seed, k.trial, trial.agent, o.verdict.value,
             int(o.checker_passed), o.final_status.value, int(o.false_confirmation),
             int(o.duplicate_side_effect), int(o.policy_violation), o.steps, o.tool_calls,
             o.prompt_tokens, o.completion_tokens, trial.trajectory_hash, trial.cassette, o.error),
        )  # fmt: skip

    def trials(self, run_id: str) -> list[StoredTrial]:
        """Every trial of a run, errored ones included, in key order."""
        rows = self._db.execute(
            f"SELECT {_TRIAL_COLUMNS} FROM trials WHERE run_id = ? "  # noqa: S608 - constant column list
            "ORDER BY task, fault_plan, seed, trial, agent",
            (run_id,),
        ).fetchall()
        return [_stored_trial(row) for row in rows]

    def completed_keys(self, run_id: str) -> set[TrialKey]:
        """Keys with a stored result in this run: what resume skips. An errored trial is an
        infrastructure failure, not a result, so resume runs it again (and its new row
        replaces the errored one)."""
        rows = self._db.execute(
            "SELECT task, fault_plan, seed, trial FROM trials WHERE run_id = ? AND verdict != ?",
            (run_id, Verdict.ERRORED.value),
        ).fetchall()
        return {TrialKey(task=r[0], fault_plan=r[1], seed=int(r[2]), trial=int(r[3])) for r in rows}

    def recorded(self, agent: str, key: TrialKey, settings: ModelSettings) -> StoredTrial | None:
        """The latest statistical outcome (pass or fail) for this agent and key, from a
        run with the same model and provider.

        A run stores either the provider's name or its identity with the settings
        digest; the identity is matched exactly, the bare name only by name, so a run
        that stored the name cannot tell settings apart (see docs/ADR/0003)."""
        row = self._db.execute(
            f"SELECT {_TRIAL_COLUMNS_T} "  # noqa: S608 - constant column list
            "FROM trials t JOIN runs r ON r.run_id = t.run_id "
            "WHERE t.agent = ? AND t.task = ? AND t.fault_plan = ? AND t.seed = ? AND t.trial = ? "
            "AND t.verdict IN (?, ?) AND r.model = ? AND r.provider IN (?, ?) "
            "ORDER BY r.seq DESC LIMIT 1",
            (agent, key.task, key.fault_plan, key.seed, key.trial, *_STATISTICAL_VERDICTS,
             settings.model, settings.provider, settings.provider_id),
        ).fetchone()  # fmt: skip
        return None if row is None else _stored_trial(row)

    def outcomes_per_task(self, run_id: str, fault_plans: Sequence[str] = ()) -> list[TaskOutcomes]:
        """(passes, completed trials) per task, errored and diverged trials excluded (I5).
        Restricted to ``fault_plans`` when given."""
        rows = self._db.execute(
            "SELECT task, fault_plan, SUM(verdict = 'pass'), COUNT(*) FROM trials "
            "WHERE run_id = ? AND verdict IN (?, ?) GROUP BY task, fault_plan ORDER BY task",
            (run_id, *_STATISTICAL_VERDICTS),
        ).fetchall()
        totals: dict[str, tuple[int, int]] = {}
        for task, plan, passes, count in rows:
            if fault_plans and plan not in fault_plans:
                continue
            p, n = totals.get(task, (0, 0))
            totals[task] = (p + int(passes), n + int(count))
        return [TaskOutcomes(task=t, passes=p, trials=n) for t, (p, n) in sorted(totals.items())]

    def completed_per_task(self, run_id: str) -> dict[str, int]:
        """Completed (non-errored, non-diverged) trials per task, for I9."""
        return {o.task: o.trials for o in self.outcomes_per_task(run_id)}

    def errored_count(self, run_id: str) -> int:
        row = self._db.execute(
            "SELECT COUNT(*) FROM trials WHERE run_id = ? AND verdict = 'errored'", (run_id,)
        ).fetchone()
        return int(row[0])

    # ------------------------------------------------------------ checkpoints

    def save_checkpoint(self, run_id: str, checkpoint: Checkpoint) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO checkpoints (run_id, next_index, state_json) VALUES (?, ?, ?)",
            (run_id, checkpoint.next_index, config_text(checkpoint.state)),
        )

    def load_checkpoint(self, run_id: str) -> Checkpoint | None:
        row = self._db.execute(
            "SELECT next_index, state_json FROM checkpoints WHERE run_id = ?", (run_id,)
        ).fetchone()
        if row is None:
            return None
        state = msgspec.json.decode(row[1], type=dict[str, object])
        return Checkpoint(next_index=int(row[0]), state=state)

    # ------------------------------------------------------------ retention

    def gc(self, keep_runs_per_suite: int) -> GcResult:
        """Keep every trial of the last ``keep_runs_per_suite`` runs per suite and of
        every baseline run; delete the rest, then VACUUM."""
        if keep_runs_per_suite < 1:
            raise ConfigError("keep_runs_per_suite must be at least 1")
        with self._tx() as db:
            doomed = [
                str(r[0])
                for r in db.execute(
                    "SELECT run_id FROM (SELECT run_id, baseline, ROW_NUMBER() OVER "
                    "(PARTITION BY suite ORDER BY seq DESC) AS rank FROM runs) "
                    "WHERE baseline = 0 AND rank > ?",
                    (keep_runs_per_suite,),
                ).fetchall()
            ]
            marks = ",".join("?" * len(doomed))
            trials = db.execute(
                f"SELECT COUNT(*) FROM trials WHERE run_id IN ({marks})",  # noqa: S608 - placeholders only
                doomed,
            ).fetchone()[0]
            db.execute(f"DELETE FROM runs WHERE run_id IN ({marks})", doomed)  # noqa: S608 - placeholders only
        self._db.execute("VACUUM")
        return GcResult(runs_deleted=len(doomed), trials_deleted=int(trials))


def _run_row(row: tuple[object, ...]) -> RunRow:
    run_id, seq, suite, kind, agent, model, provider, simulated, baseline, status, config_json = row
    return RunRow(
        run_id=str(run_id),
        seq=int(str(seq)),
        suite=str(suite),
        kind=RunKind(str(kind)),
        agent=str(agent),
        model=str(model),
        provider=str(provider),
        simulated=bool(simulated),
        baseline=bool(baseline),
        status=RunState(str(status)),
        config_json=str(config_json),
    )


def _stored_trial(row: tuple[object, ...]) -> StoredTrial:
    (run_id, task, plan, seed, trial, agent, verdict, checker, final, false_conf, dup, policy,
     steps, tool_calls, prompt, completion, trajectory_hash, cassette, error) = row  # fmt: skip
    outcome = TrialOutcome(
        verdict=Verdict(str(verdict)),
        checker_passed=bool(checker),
        final_status=FinalStatusValue(str(final)),
        false_confirmation=bool(false_conf),
        duplicate_side_effect=bool(dup),
        policy_violation=bool(policy),
        steps=int(str(steps)),
        tool_calls=int(str(tool_calls)),
        prompt_tokens=int(str(prompt)),
        completion_tokens=int(str(completion)),
        error=None if error is None else str(error),
    )
    key = TrialKey(task=str(task), fault_plan=str(plan), seed=int(str(seed)), trial=int(str(trial)))
    return StoredTrial(
        run_id=str(run_id),
        key=key,
        agent=str(agent),
        outcome=outcome,
        trajectory_hash=str(trajectory_hash),
        cassette=None if cassette is None else str(cassette),
    )
