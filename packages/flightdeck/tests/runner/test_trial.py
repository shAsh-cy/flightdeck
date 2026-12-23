"""One trial end to end on the fakes: record, strict replay, replay-then-live,
verdict rules, and the supervisor's handling of failures (I5)."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import msgspec
import pytest
from fakes import (
    INFO,
    SECRET,
    FakeCassetteStore,
    FakeFaultStage,
    FakeProvider,
    FakeProviderSource,
    FakeSuite,
    make_parts,
)

from flightdeck.contracts.cassette import GENESIS_HASH, FinalStatusValue, Mode, StepRecord, Verdict
from flightdeck.contracts.errors import ConfigError, QuotaExhaustedError
from flightdeck.runner.harness import Worker
from flightdeck.runner.spec import TrialResult, TrialSpec
from flightdeck.runner.trial import TrialRunner, branch_corpus, seed_state


def spec(task: str = "alpha-01", mode: Mode = Mode.RECORD, agent: str = "loop", **kw: object) -> TrialSpec:
    subject = task.split("-", maxsplit=1)[0] if not task.startswith("crash") else "beta"
    fields: dict[str, object] = {
        "run_id": "run-000001",
        "corpus": "sim",
        "agent": agent,
        "agent_id": f"{agent}@000000000000",
        "provider": "fake",
        "model": "fake-model",
        "simulated": True,
        "subject": subject,
        "task": task,
        "era": "2025-11-25",
        "fault_plan": "clean",
        "seed": 7,
        "trial": 0,
        "mode": mode,
    }
    fields.update(kw)
    return msgspec.convert(fields, TrialSpec)


class Rig:
    def __init__(self, tmp_path: Path, provider: FakeProvider | None = None, timeout_s: float = 30.0) -> None:
        self.suite = FakeSuite()
        self.cassettes = FakeCassetteStore()
        self.providers = FakeProviderSource(provider or FakeProvider())
        self.parts, self.registry = make_parts(self.providers)
        self.runner = TrialRunner(self.parts, self.suite, self.cassettes, INFO, timeout_s=timeout_s)  # type: ignore[arg-type]
        self.worker = Worker(0, tmp_path, self.suite)  # type: ignore[arg-type]

    async def run(self, s: TrialSpec):  # type: ignore[no-untyped-def]
        return await self.runner.run(s, self.worker)


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


async def test_record_produces_a_passing_trial_and_a_cassette(rig: Rig) -> None:
    result = await rig.run(spec())
    assert result.outcome.verdict is Verdict.PASS
    assert result.outcome.final_status is FinalStatusValue.DONE
    assert (result.outcome.steps, result.outcome.tool_calls) == (3, 1)
    assert (result.outcome.prompt_tokens, result.outcome.completion_tokens) == (20, 4)
    assert (result.tool_forwards, result.model_forwards, result.live_tokens) == (1, 2, 24)
    assert result.cassette == "sim/alpha/alpha-01/clean/s7-t0"
    manifest = rig.cassettes.saved[result.cassette].manifest
    assert manifest.trajectory_hash == result.trajectory_hash
    assert manifest.agent == "loop@000000000000"
    assert manifest.outcome == result.outcome
    assert manifest.parent is None
    assert manifest.final_state_digest
    assert len(rig.registry) == 0, "the gateway route is removed after the trial"


async def test_strict_replay_reproduces_the_recording_without_side_effects(rig: Rig) -> None:
    recorded = await rig.run(spec())
    replayed = await rig.run(spec(mode=Mode.REPLAY, run_id="run-000002"))
    assert replayed.matched
    assert replayed.outcome == recorded.outcome
    assert replayed.trajectory_hash == recorded.trajectory_hash
    assert (replayed.tool_forwards, replayed.model_forwards, replayed.live_tokens) == (0, 0, 0)


async def test_strict_replay_of_a_changed_agent_diverges(rig: Rig) -> None:
    await rig.run(spec())
    result = await rig.run(spec(mode=Mode.REPLAY, agent="chatty"))
    assert result.outcome.verdict is Verdict.DIVERGED
    assert not result.matched
    assert result.trajectory_hash == ""
    assert result.tool_forwards == 0


@pytest.mark.parametrize(
    ("agent", "reason"),
    [
        ("short", "replay made 1 exchanges, recording has 3"),
        ("liar", "final_state: final status failed, recorded done"),
    ],
)
async def test_replay_that_raises_nothing_can_still_mismatch(rig: Rig, agent: str, reason: str) -> None:
    await rig.run(spec())
    result = await rig.run(spec(mode=Mode.REPLAY, agent=agent))
    assert result.outcome.verdict is Verdict.DIVERGED
    assert result.outcome.error == reason


async def test_replay_of_a_tampered_chain_is_errored(rig: Rig) -> None:
    recorded = await rig.run(spec())
    assert recorded.cassette is not None
    rig.cassettes.saved[recorded.cassette].tampered = True
    result = await rig.run(spec(mode=Mode.REPLAY))
    assert result.outcome.verdict is Verdict.ERRORED
    assert result.outcome.error == "chain: the recorded hash chain does not verify"


async def test_wrong_final_status_is_a_fail_even_when_the_checker_passes(rig: Rig) -> None:
    result = await rig.run(spec(task="alpha-02"))
    assert result.outcome.checker_passed
    assert result.outcome.verdict is Verdict.FAIL


async def test_replay_then_live_reuses_the_baseline_when_nothing_changed(rig: Rig) -> None:
    recorded = await rig.run(spec())
    result = await rig.run(spec(mode=Mode.REPLAY_THEN_LIVE))
    assert result.outcome == recorded.outcome
    assert result.trajectory_hash == recorded.trajectory_hash
    assert result.tool_forwards + result.model_forwards == 0


async def test_replay_then_live_records_a_branch_for_a_changed_agent(rig: Rig) -> None:
    recorded = await rig.run(spec())
    result = await rig.run(spec(mode=Mode.REPLAY_THEN_LIVE, agent="chatty"))
    assert result.outcome.verdict is Verdict.PASS
    assert result.model_forwards == 2
    assert result.cassette == f"{branch_corpus('sim', 'chatty@000000000000')}/alpha/alpha-01/clean/s7-t0"
    branch = rig.cassettes.saved[result.cassette].manifest
    assert branch.parent == recorded.trajectory_hash
    assert branch.corpus == "sim-branches-chatty-000000000000"


async def test_a_branch_tells_the_fault_stages_about_the_replayed_prefix(rig: Rig) -> None:
    # ADR 0004: the fault decision for a live call must not depend on whether earlier
    # calls were replayed, so the fault stage must see the prefix the cassette served.
    stages: list[FakeFaultStage] = []

    def fault_stage(*args: object) -> FakeFaultStage:
        stages.append(FakeFaultStage(*args))  # type: ignore[arg-type]
        return stages[-1]

    rig.runner = TrialRunner(
        dataclasses.replace(rig.parts, fault_stage=fault_stage),  # type: ignore[arg-type]
        rig.suite,  # type: ignore[arg-type]
        rig.cassettes,  # type: ignore[arg-type]
        INFO,
    )
    recorded = await rig.run(spec())
    assert [stage.observed for stage in stages] == [[], []], "recording replays nothing"
    result = await rig.run(spec(mode=Mode.REPLAY_THEN_LIVE, agent="late"))
    assert result.model_forwards == 1, "the branch starts at the second model call"
    tool, model = stages[2:]
    steps = rig.cassettes.saved[recorded.cassette or ""].records
    assert tool.observed == [(steps[1].key, 0, "tools/call")]
    assert model.observed == [(steps[0].key, 0, "POST /v1/chat/completions")]


async def test_a_crashed_tool_server_is_errored_not_a_failure(rig: Rig) -> None:
    result = await rig.run(spec(task="crash-01"))
    assert result.outcome.verdict is Verdict.ERRORED
    assert "ToolServerError" in (result.outcome.error or "")
    # The call the server never answered is a step of the trial, without a response.
    steps = recorded_steps(rig, result)
    assert [(s.step, s.response is None) for s in steps] == [(0, False), (1, True)]


def recorded_steps(rig: Rig, result: TrialResult) -> list[StepRecord]:
    """The steps of the cassette ``result`` names, whose manifest must describe them."""
    assert result.cassette is not None
    saved = rig.cassettes.saved[result.cassette]
    assert saved.manifest.trajectory_hash == result.trajectory_hash != GENESIS_HASH
    assert saved.manifest.steps == len(saved.records) == result.outcome.steps
    assert saved.manifest.outcome == result.outcome
    return saved.records


async def test_a_replay_then_live_trial_that_stops_in_the_prefix_leaves_its_steps(rig: Rig) -> None:
    # "short" makes the recorded first request, then ends: nothing ever went live.
    recorded = await rig.run(spec())
    result = await rig.run(spec(mode=Mode.REPLAY_THEN_LIVE, agent="short"))
    assert (result.model_forwards, result.tool_forwards) == (0, 0)
    steps = recorded_steps(rig, result)
    assert recorded.cassette is not None
    whole = rig.cassettes.saved[recorded.cassette].records
    assert [s.hash for s in steps] == [whole[0].hash]
    manifest = rig.cassettes.saved[result.cassette or ""].manifest
    assert (manifest.parent, manifest.branch_step) == (recorded.trajectory_hash, None)


@pytest.mark.parametrize("mode", [Mode.RECORD, Mode.REPLAY_THEN_LIVE])
async def test_an_agent_that_crashes_after_a_request_leaves_its_steps(rig: Rig, mode: Mode) -> None:
    await rig.run(spec())
    result = await rig.run(spec(mode=mode, agent="crash-late"))
    assert result.outcome.verdict is Verdict.FAIL
    assert [s.response is None for s in recorded_steps(rig, result)] == [False]


async def test_a_request_in_flight_at_the_timeout_is_a_step_without_a_response(tmp_path: Path) -> None:
    rig = Rig(tmp_path, timeout_s=0.5)
    result = await rig.run(spec(agent="stalled"))
    assert result.outcome.error == "TimeoutError: the agent did not finish within 0.5 s"
    assert [s.response is None for s in recorded_steps(rig, result)] == [False, True]


async def test_a_recorded_crash_replays_as_the_same_crash_only(rig: Rig) -> None:
    recorded = await rig.run(spec(agent="crash-late"))
    replayed = await rig.run(spec(mode=Mode.REPLAY, agent="crash-late"))
    assert replayed.matched
    assert replayed.trajectory_hash == recorded.trajectory_hash
    assert replayed.outcome == recorded.outcome
    changed = await rig.run(spec(mode=Mode.REPLAY, agent="short"))
    assert not changed.matched
    assert changed.outcome.error == f"verdict: the recording ended with {recorded.outcome.error}"


async def test_an_errored_recording_never_counts_as_replayed(rig: Rig) -> None:
    recorded = await rig.run(spec(task="crash-01"))
    replayed = await rig.run(spec(mode=Mode.REPLAY, task="crash-01"))
    assert not replayed.matched
    assert replayed.outcome.verdict is Verdict.DIVERGED, (recorded, replayed)


async def test_a_cassette_that_cannot_be_written_leaves_the_failure_as_the_outcome(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def full(*_args: object) -> Path:
        raise OSError("no space left on device")

    monkeypatch.setattr("fakes.FakeWriter.finish", full)
    result = await rig.run(spec(agent="crash-late"))
    assert result.outcome.error == "RuntimeError: agent broke after its first reply"
    assert (result.cassette, result.trajectory_hash) == (None, "")
    assert "no space left" in caplog.text


async def test_a_branch_names_the_step_where_it_went_live(rig: Rig) -> None:
    await rig.run(spec())
    late = await rig.run(spec(mode=Mode.REPLAY_THEN_LIVE, agent="late"))
    assert rig.cassettes.saved[late.cassette or ""].manifest.branch_step == 2
    again = await rig.run(spec(agent="late", trial=1))
    assert rig.cassettes.saved[again.cassette or ""].manifest.branch_step is None, "a recording is no branch"


async def test_a_provider_failure_is_errored_even_if_the_agent_copes(tmp_path: Path) -> None:
    rig = Rig(tmp_path, FakeProvider(fail=True))
    result = await rig.run(spec())
    assert result.outcome.verdict is Verdict.ERRORED
    assert result.outcome.error == "ProviderError: upstream returned 502"


async def test_an_exception_from_the_agent_is_a_failure_with_its_error_redacted(rig: Rig) -> None:
    # The agent's own code raised: an agent failure, not infrastructure (I5 covers only
    # failures Flightdeck did not inject in its own components and dependencies).
    result = await rig.run(spec(agent="raise"))
    assert result.outcome.verdict is Verdict.FAIL
    assert result.outcome.error == "RuntimeError: agent broke with <redacted>"
    assert result.outcome.final_status is FinalStatusValue.MISSING
    assert result.cassette is None
    assert SECRET not in json.dumps(msgspec.to_builtins(result))


async def test_a_hung_agent_times_out_as_a_failure(tmp_path: Path) -> None:
    rig = Rig(tmp_path, timeout_s=0.05)
    result = await rig.run(spec(agent="hang"))
    assert result.outcome.verdict is Verdict.FAIL
    assert result.outcome.error == "TimeoutError: the agent did not finish within 0.05 s"


async def test_an_agent_exception_in_strict_replay_is_a_divergence(rig: Rig) -> None:
    await rig.run(spec())
    result = await rig.run(spec(mode=Mode.REPLAY, agent="raise"))
    assert result.outcome.verdict is Verdict.DIVERGED
    assert result.outcome.error == "agent: RuntimeError: agent broke with <redacted>"
    assert not result.matched


async def test_a_flightdeck_bug_reaching_the_agent_is_errored(tmp_path: Path) -> None:
    # A component of Flightdeck (here the provider adapter) raised something that is not
    # a FlightdeckError; the agent sees it as its own exception, but the trial is errored.
    rig = Rig(tmp_path, FakeProvider(bug=True))
    result = await rig.run(spec())
    assert result.outcome.verdict is Verdict.ERRORED
    assert result.outcome.error == "KeyError: 'choices'"


async def test_a_failure_while_setting_up_is_errored(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(task_id: str, dest: Path) -> None:
        raise OSError(f"disk full near {SECRET}")

    monkeypatch.setattr(rig.suite, "seed_state", broken)
    result = await rig.run(spec())
    assert result.outcome.verdict is Verdict.ERRORED
    assert result.outcome.error == "OSError: disk full near <redacted>"
    assert len(rig.registry) == 0


async def test_quota_exhaustion_stops_the_trial(tmp_path: Path) -> None:
    rig = Rig(tmp_path, FakeProvider(quota_after=0))
    with pytest.raises(QuotaExhaustedError):
        await rig.run(spec())


async def test_faults_follow_the_plan_and_are_seeded(tmp_path: Path) -> None:
    first = await Rig(tmp_path / "a").run(spec(fault_plan="flaky", trial=3))
    second = await Rig(tmp_path / "b").run(spec(fault_plan="flaky", trial=3))
    assert first.trajectory_hash == second.trajectory_hash
    assert first.outcome == second.outcome


async def test_unknown_task_and_mode_are_config_errors(rig: Rig) -> None:
    with pytest.raises(ConfigError):
        await rig.run(spec(task="nope-01"))
    await rig.run(spec())
    with pytest.raises(ConfigError):
        await rig.run(spec(mode=Mode.EXPLORE))
    with pytest.raises(ConfigError):
        await rig.run(spec(era="1999-01-01"))


async def test_the_provider_is_keyed_on_the_trial_and_plan(rig: Rig) -> None:
    await rig.run(spec(trial=2))
    [(task, trial, plan_hash)] = rig.providers.seen
    assert (task, trial) == ("alpha-01", 2)
    assert plan_hash == rig.parts.plans.load("clean").plan_hash


def test_seeding_replaces_the_state_and_removes_stale_sidecars(tmp_path: Path) -> None:
    dest = tmp_path / "w0" / "alpha.sqlite"
    dest.parent.mkdir()
    dest.write_text("old")
    (tmp_path / "w0" / "alpha.sqlite-wal").write_text("stale log")
    seed_state(FakeSuite(), "alpha-01", dest)  # type: ignore[arg-type]
    assert json.loads(dest.read_text()) == {"count": 0, "task": "alpha-01"}
    assert not (tmp_path / "w0" / "alpha.sqlite-wal").exists()
    assert not (tmp_path / "w0" / "alpha.sqlite.seeding").exists()


def test_tokens_differ_per_trial() -> None:
    assert spec(trial=0).token() != spec(trial=1).token()
    assert spec().token() == spec().token()


def test_branch_corpus_is_one_safe_path_component() -> None:
    from flightdeck.cassette.files import safe_component

    name = branch_corpus("sim", "loop@0123456789ab")
    assert safe_component(name) == name
