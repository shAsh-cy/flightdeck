"""Trial plans (E1, E4), the gate executor and replay fidelity on the fakes."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterator
from pathlib import Path

import msgspec
import pytest
from fakes import INFO, TASKS, FakeCassetteStore, FakeProvider, FakeProviderSource, FakeSuite, make_parts

from flightdeck.contracts.cassette import FinalStatusValue, Manifest, Mode, TrialOutcome, Verdict
from flightdeck.contracts.config import Config, Limits, ProviderConfig
from flightdeck.contracts.errors import ConfigError, QuotaExhaustedError
from flightdeck.contracts.ports import TrialKey
from flightdeck.runner.batch import stored_trial
from flightdeck.runner.executor import AgentBinding, GateExecutor
from flightdeck.runner.experiment import (
    ResultsFile,
    estimate_duration,
    format_duration,
    open_run,
    results_path,
    run_experiment,
)
from flightdeck.runner.fidelity import FidelityContext, is_clean, mismatch_reason, replay_corpus
from flightdeck.runner.harness import Harness, make_workers
from flightdeck.runner.identity import provider_identity
from flightdeck.runner.plan import (
    MASTER_SEED,
    ExperimentDef,
    SpecFactory,
    e1_corpus,
    experiment,
    single_class_plans,
)
from flightdeck.runner.spec import TrialResult
from flightdeck.runner.store import NewRun, RunKind, RunState, SqliteRunStore
from flightdeck.runner.trial import TrialRunner

TASK_IDS = [f"{s}-{i:02d}" for s in ("refunds", "catalog", "calendar") for i in range(1, 9)]


class Task:
    def __init__(self, task_id: str) -> None:
        self.id = task_id
        self.subject = task_id.split("-", maxsplit=1)[0]
        self.fault_eligible = ()
        self.era = "2026-07-28"
        self.expected_status = "done"


def test_e1_corpus_has_744_trajectories_in_two_parts() -> None:
    keys = e1_corpus(TASK_IDS)
    assert len(keys) == 744
    assert len(set(keys)) == 744
    gate = [k for k in keys if k.fault_plan in ("clean", "mixed-30")]
    assert len(gate) == 24 * 2 * 8
    assert {k.trial for k in keys if k not in gate} == {0}
    assert {k.seed for k in keys} == {MASTER_SEED}
    assert len(single_class_plans()) == 15
    assert "tool-timeout_before_commit-30" in single_class_plans()
    assert "model-length_cutoff-30" in single_class_plans()


def test_experiment_grids_match_the_preregistration() -> None:
    tasks = [Task(t) for t in reversed(TASK_IDS)]
    assert len(experiment("E4a").keys(tasks)) == 576
    e4b = experiment("E4b").keys(tasks)
    assert len(e4b) == 192
    assert {k.task for k in e4b} == {
        f"{s}-{i:02d}" for s in ("refunds", "catalog", "calendar") for i in (1, 2, 3, 4)
    }
    with pytest.raises(ConfigError):
        experiment("E9")


def test_spec_factory_rejects_unknown_tasks() -> None:
    factory = SpecFactory(
        tasks={}, corpus="c", agent="a", agent_id="a@1", provider="p", model="m", simulated=False
    )
    with pytest.raises(ConfigError):
        factory.spec("run-000001", TrialKey(task="x", fault_plan="clean", seed=1, trial=0), Mode.RECORD)


def test_estimates_say_where_they_come_from() -> None:
    local = ProviderConfig(kind="openai", model="m", concurrency=1)
    default = estimate_duration(576, "local", local, None)
    assert default.source == "config defaults"
    assert default.seconds == 576 * 90.0
    calibrated = estimate_duration(576, "local", local, {"local": 30.0})
    assert (calibrated.source, calibrated.seconds) == ("calibration", 576 * 30.0)
    groq = ProviderConfig(
        kind="openai", model="m", concurrency=2, limits=Limits(requests_per_minute=30, requests_per_day=1000)
    )
    assert estimate_duration(192, "groq", groq, None).seconds == 192 * 5 / 1000 * 86400
    tokens = msgspec.structs.replace(groq.limits, tokens_per_minute=8000, tokens_per_day=200000)
    limited = estimate_duration(192, "groq", msgspec.structs.replace(groq, limits=tokens), None)
    assert format_duration(limited.seconds) == "3.8 days", "the daily token limit is the slowest"
    assert format_duration(30) == "1 min"
    assert format_duration(3 * 3600 + 60) == "3 h 1 min"
    assert format_duration(3 * 86400) == "3.0 days"


def test_results_path_is_safe_for_model_names(tmp_path: Path) -> None:
    assert (
        results_path(tmp_path, "E4b", "org/model:v1") == tmp_path / "experiments" / "E4b-org_model_v1.jsonl"
    )


class World:
    def __init__(self, tmp_path: Path, provider: FakeProvider | None = None) -> None:
        self.suite = FakeSuite()
        self.cassettes = FakeCassetteStore()
        parts, _ = make_parts(FakeProviderSource(provider or FakeProvider()))
        self.runner = TrialRunner(parts, self.suite, self.cassettes, INFO)  # type: ignore[arg-type]
        self.harness = Harness(self.runner, make_workers(2, tmp_path, self.suite), 4)  # type: ignore[arg-type]
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.store = SqliteRunStore(tmp_path / "runs.sqlite")
        self.factory = SpecFactory(
            tasks={t.id: t for t in TASKS},  # type: ignore[misc]
            corpus="sim",
            agent="loop",
            agent_id="loop@base",
            provider="fake",
            model="fake-model",
            simulated=True,
        )

    def new_run(self, kind: RunKind = RunKind.RECORD) -> str:
        """A run as the CLI creates one: with the factory's provider name and model."""
        f = self.factory
        new = NewRun(
            suite="s",
            kind=kind,
            agent="loop@base",
            model=f.model,
            provider=f.provider,
            simulated=True,
            config={},
        )
        return self.store.create_run(new).run_id

    async def record(self, keys: list[TrialKey]) -> str:
        run_id = self.new_run()
        for key in keys:
            result = await self.harness.run_one(self.factory.spec(run_id, key, Mode.RECORD))
            self.store.record_trial(stored_trial(run_id, result))
        return run_id


@pytest.fixture
def make_world(tmp_path: Path) -> Iterator[Callable[..., World]]:
    made: list[World] = []

    def make(folder: str = "w", provider: FakeProvider | None = None) -> World:
        made.append(World(tmp_path / folder, provider))
        return made[-1]

    yield make
    for world in made:
        world.store.close()


CONTEXT = FidelityContext(cassette_dir="cassettes", simulated=True, command="flightdeck replay --all")

KEY = TrialKey(task="alpha-01", fault_plan="clean", seed=5, trial=0)


async def test_gate_executor_replays_runs_and_recalls(make_world: Callable[..., World]) -> None:
    world = make_world()
    await world.record([KEY])
    agents = {
        "loop@base": AgentBinding(name="loop", identity="loop@base", runner=world.runner),
        "chatty@cand": AgentBinding(name="chatty", identity="chatty@cand", runner=world.runner),
    }
    gate_run = world.new_run(RunKind.GATE)
    executor = GateExecutor(
        world.harness, world.store, world.cassettes, world.factory, agents.__getitem__, gate_run
    )

    assert await executor.replay_clean("loop@base", KEY)
    assert not await executor.replay_clean("chatty@cand", KEY)
    missing = TrialKey(task="beta-01", fault_plan="clean", seed=5, trial=0)
    assert not await executor.replay_clean("loop@base", missing)

    record = await executor.run("chatty@cand", KEY)
    assert record.outcome.verdict is Verdict.PASS
    assert record.agent == "chatty@cand"
    assert record.tokens == 24
    fresh = await executor.run("loop@base", missing)
    assert fresh.tokens == 24
    assert not world.cassettes.exists(world.factory.ref(missing)), "the baseline corpus is never written"
    assert "sim-branches-loop-base/beta/beta-01/clean/s5-t0" in world.cassettes.saved
    assert len(world.store.trials(gate_run)) == 2

    recalled = executor.recorded("chatty@cand", KEY)
    assert recalled is not None
    assert (recalled.outcome, recalled.tokens) == (record.outcome, 0)
    assert (
        executor.recorded("loop@base", TrialKey(task="alpha-02", fault_plan="clean", seed=5, trial=0)) is None
    )
    with pytest.raises(ConfigError):
        executor.recorded("nobody", KEY)

    recording = GateExecutor(
        world.harness, world.store, world.cassettes, world.factory, agents.__getitem__, gate_run, Mode.RECORD
    )
    live = await recording.run("loop@base", KEY)
    assert live.tokens == 24, "record mode runs live even where a baseline cassette exists"
    with pytest.raises(ConfigError, match="replay-then-live or record"):
        GateExecutor(
            world.harness,
            world.store,
            world.cassettes,
            world.factory,
            agents.__getitem__,
            gate_run,
            Mode.REPLAY,
        )


async def test_replay_fidelity_counts_matches_and_side_effects(make_world: Callable[..., World]) -> None:
    world = make_world()
    keys = [
        TrialKey(task=t, fault_plan=p, seed=5, trial=0)
        for t in ("alpha-01", "beta-01")
        for p in ("clean", "flaky")
    ]
    await world.record(keys)
    report = await replay_corpus(
        world.store, world.harness, world.cassettes, world.factory, world.new_run(RunKind.RUN), CONTEXT
    )
    assert (report.replayed, report.matched, report.model_tokens, report.tool_side_effects) == (4, 4, 0, 0)
    assert report.mismatches == ()

    changed = world.factory.for_agent("chatty", "chatty@cand")
    report = await replay_corpus(
        world.store, world.harness, world.cassettes, changed, world.new_run(RunKind.RUN), CONTEXT
    )
    assert report.matched == 0
    assert (report.simulated, report.command) == (True, "flightdeck replay --all")
    trajectories = [m.trajectory for m in report.mismatches]
    assert trajectories == sorted(trajectories)
    assert trajectories[0] == "cassettes/sim/alpha/alpha-01/clean/s5-t0"
    assert all(m.reason.startswith("divergence: ") for m in report.mismatches)
    assert not is_clean(report)


@pytest.mark.parametrize(
    "change",
    [
        {"provider_id": "fake@other-settings"},
        {"model": "other-model"},
        {"provider": "other", "provider_id": ""},
    ],
)
async def test_replay_is_not_clean_when_the_model_settings_changed(
    make_world: Callable[..., World], change: dict[str, str]
) -> None:
    world = make_world()
    world.factory = dataclasses.replace(world.factory, provider_id="fake@settings")
    await world.record([KEY])
    agents = {"loop@base": AgentBinding(name="loop", identity="loop@base", runner=world.runner)}
    run_id = world.new_run(RunKind.GATE)

    def executor(factory: SpecFactory) -> GateExecutor:
        return GateExecutor(world.harness, world.store, world.cassettes, factory, agents.__getitem__, run_id)

    assert world.cassettes.saved["sim/alpha/alpha-01/clean/s5-t0"].manifest.provider == "fake@settings"
    assert await executor(world.factory).replay_clean("loop@base", KEY)
    changed = dataclasses.replace(world.factory, **change)
    assert not await executor(changed).replay_clean("loop@base", KEY), "same code, other model settings"


@pytest.mark.parametrize(
    "change",
    [
        {"provider_id": "fake@other-settings"},
        {"model": "other-model"},
        {"provider": "other", "provider_id": ""},
    ],
)
async def test_a_live_trial_never_reuses_a_recording_made_with_other_model_settings(
    make_world: Callable[..., World], change: dict[str, str]
) -> None:
    # Replay-then-live serves the baseline's recorded model responses until the first
    # miss. With other model settings the candidate would inherit the baseline's
    # outcome without its own model ever answering, so the trial is recorded live.
    world = make_world()
    world.factory = dataclasses.replace(world.factory, provider_id="fake@settings")
    await world.record([KEY])
    agents = {"loop@base": AgentBinding(name="loop", identity="loop@base", runner=world.runner)}
    run_id = world.new_run(RunKind.GATE)

    def executor(factory: SpecFactory) -> GateExecutor:
        return GateExecutor(world.harness, world.store, world.cassettes, factory, agents.__getitem__, run_id)

    same = await executor(world.factory).run("loop@base", KEY)
    assert same.tokens == 0, "same settings: the recording is replayed"
    changed = dataclasses.replace(world.factory, **change)
    record = await executor(changed).run("loop@base", KEY)
    assert record.tokens == 24, "other settings: every model call is live"
    branch = world.cassettes.saved["sim-branches-loop-base/alpha/alpha-01/clean/s5-t0"]
    assert branch.manifest.parent is None
    assert branch.manifest.provider == changed.recorded_provider


async def test_stored_outcomes_are_recalled_only_for_the_same_model_settings(
    make_world: Callable[..., World],
) -> None:
    world = make_world()
    await world.record([KEY])
    agents = {"loop@base": AgentBinding(name="loop", identity="loop@base", runner=world.runner)}
    run_id = world.new_run(RunKind.GATE)

    def executor(factory: SpecFactory) -> GateExecutor:
        return GateExecutor(world.harness, world.store, world.cassettes, factory, agents.__getitem__, run_id)

    assert executor(world.factory).recorded("loop@base", KEY) is not None
    for change in ({"provider": "local"}, {"model": "other-model"}):
        other = dataclasses.replace(world.factory, **change)
        assert executor(other).recorded("loop@base", KEY) is None, change


def test_provider_identity_covers_response_shaping_settings_only() -> None:
    base = ProviderConfig(kind="simulated", model="sim-v1", competence=0.9)
    same = provider_identity("simulated", base)
    assert same.startswith("simulated@")
    assert provider_identity("simulated", msgspec.structs.replace(base, concurrency=9, timeout_s=1)) == same
    assert provider_identity("simulated", msgspec.structs.replace(base, competence=0.6)) != same
    assert provider_identity("simulated", msgspec.structs.replace(base, model="sim-v2")) != same
    hosted = ProviderConfig(kind="openai", model="m", competence=0.9)
    assert provider_identity("local", msgspec.structs.replace(hosted, competence=0.1)) == provider_identity(
        "local", hosted
    )
    warm = msgspec.structs.replace(hosted, extra_body={"temperature": 1.0})
    assert provider_identity("local", warm) != provider_identity("local", hosted)


def test_the_committed_corpus_still_names_the_configured_simulated_model() -> None:
    """A change to the identity of the simulated provider would refuse cassettes/sim."""
    repo = Path(__file__).resolve().parents[4]
    config = msgspec.toml.decode((repo / "flightdeck.toml").read_bytes(), type=Config)
    manifest = next((repo / "cassettes" / "sim").glob("*/*/*/*/manifest.json"))
    recorded = msgspec.json.decode(manifest.read_bytes(), type=Manifest).provider
    assert provider_identity("simulated", config.providers["simulated"]) == recorded


def test_mismatch_reasons_name_their_category(make_world: Callable[..., World]) -> None:
    spec = make_world().factory.spec("run-000001", KEY, Mode.REPLAY)

    def result(verdict: Verdict, error: str | None) -> TrialResult:
        outcome = TrialOutcome(
            verdict=verdict, checker_passed=False, final_status=FinalStatusValue.DONE, error=error
        )
        return TrialResult(spec=spec, outcome=outcome, trajectory_hash="")

    assert mismatch_reason(result(Verdict.ERRORED, "chain: broken")) == "chain: broken"
    assert mismatch_reason(result(Verdict.DIVERGED, "final_state: x")) == "final_state: x"
    assert mismatch_reason(result(Verdict.DIVERGED, "step 2")) == "divergence: step 2"
    assert mismatch_reason(result(Verdict.ERRORED, "boom")) == "verdict: errored: boom"
    assert mismatch_reason(result(Verdict.PASS, None)) == "verdict: pass"


async def test_experiment_runs_resumably_and_writes_jsonl(
    tmp_path: Path, make_world: Callable[..., World]
) -> None:
    world = make_world("w", FakeProvider(quota_after=7))
    small = ExperimentDef(id="E4x", plans=("clean",), trials=2)
    run = open_run(world.store, world.factory, "s", small, resume=True)
    out = ResultsFile(path=results_path(tmp_path, small.id, "fake-model"), run=run, experiment=small.id)
    with pytest.raises(QuotaExhaustedError):
        await run_experiment(world.store, world.harness, world.factory, small, run, out)
    partial = out.path.read_text().splitlines()
    assert 0 < len(partial) < 8

    resumed = open_run(world.store, world.factory, "s", small, resume=True)
    assert resumed.run_id == run.run_id
    other = open_run(world.store, world.factory, "s", small, resume=False)
    assert other.run_id != run.run_id
    world.store.set_status(other.run_id, RunState.FAILED)

    world.harness = make_world("fresh").harness
    summary = await run_experiment(world.store, world.harness, world.factory, small, resumed, out)
    assert summary.skipped == len(partial)
    lines = out.path.read_text().splitlines()
    assert len(lines) == 8
    assert lines == sorted(lines, key=lambda line: line.split('"key":')[1])
    # crash-01 errored on both trials, so the finished run still has trials to retry.
    assert world.store.run(run.run_id).status is RunState.RESUMABLE
    again = open_run(world.store, world.factory, "s", small, resume=True)
    assert again.run_id == run.run_id
    retried = await run_experiment(world.store, world.harness, world.factory, small, again, out)
    assert (retried.skipped, retried.ran) == (6, 2)


async def test_an_experiment_without_errored_trials_is_complete(
    tmp_path: Path, make_world: Callable[..., World]
) -> None:
    world = make_world("w")
    tasks = {name: task for name, task in world.factory.tasks.items() if name != "crash-01"}
    factory = dataclasses.replace(world.factory, tasks=tasks)
    small = ExperimentDef(id="E4x", plans=("clean",), trials=1)
    run = open_run(world.store, factory, "s", small, resume=True)
    out = ResultsFile(path=results_path(tmp_path, small.id, "m"), run=run, experiment=small.id)
    await run_experiment(world.store, world.harness, factory, small, run, out)
    assert world.store.run(run.run_id).status is RunState.COMPLETE
    assert open_run(world.store, factory, "s", small, resume=True).run_id != run.run_id
