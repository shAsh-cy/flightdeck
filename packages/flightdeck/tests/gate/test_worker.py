"""The worker entry point in-process: factory resolution, output and exit codes."""

from __future__ import annotations

import msgspec
import pytest
from gate_fakes import FakeExecutor, errored

from flightdeck.contracts.cassette import Verdict
from flightdeck.contracts.errors import ConfigError
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.contracts.ports import TrialKey, TrialRecord
from flightdeck.contracts.results import Decision, GateResult, Strategy
from flightdeck.gate.errors import GateError
from flightdeck.gate.worker import WorkerSpec, main, record_trial, resolve_factory, run_worker


def test_resolve_factory_finds_the_callable() -> None:
    import fake_worker_factory

    assert resolve_factory("fake_worker_factory:make") is fake_worker_factory.make


@pytest.mark.parametrize(
    "target",
    [
        "no_colon",
        ":make",
        "fake_worker_factory:",
        "no_such_module_x:make",
        "fake_worker_factory:absent",
        "fake_worker_factory:NOT_CALLABLE",
    ],
)
def test_resolve_factory_rejects_bad_targets(target: str) -> None:
    with pytest.raises(ConfigError):
        resolve_factory(target)


async def test_run_worker_builds_the_requested_strategy() -> None:
    import fake_worker_factory

    spec = WorkerSpec(change="M16", strategy=Strategy.SEQUENTIAL, overrides={"competence": 0.2})
    result = await run_worker(spec, fake_worker_factory.make)
    assert result.strategy is Strategy.SEQUENTIAL
    assert result.decision is Decision.REGRESSION
    assert result.tokens == 17 * 3  # 17 straight regressions at 3 tokens each


def test_main_prints_a_gate_result(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(
        [
            "--factory",
            "fake_worker_factory:make",
            "--change",
            "M16",
            "--strategy",
            "fixed-n",
            "--overrides",
            '{"competence": 0.1}',
        ]
    )
    assert code == ExitCode.OK
    result = msgspec.json.decode(capsys.readouterr().out, type=GateResult)
    assert result.strategy is Strategy.FIXED_N
    assert result.decision is Decision.REGRESSION


@pytest.mark.parametrize(
    ("factory", "overrides", "message"),
    [
        ("fake_worker_factory:make", "[1]", "JSON object"),
        ("fake_worker_factory:make", "{bad", "Expecting"),
        ("nope:make", "{}", "cannot import"),
    ],
)
def test_main_reports_errors_with_exit_code_three(
    capsys: pytest.CaptureFixture[str], factory: str, overrides: str, message: str
) -> None:
    code = main(
        ["--factory", factory, "--change", "M1", "--strategy", "sequential", "--overrides", overrides]
    )
    assert code == ExitCode.ERROR
    captured = capsys.readouterr()
    assert captured.out == ""
    assert message in captured.err


def test_main_turns_unexpected_failures_into_exit_code_three(caplog: pytest.LogCaptureFixture) -> None:
    code = main(["--factory", "fake_worker_factory:explode", "--change", "M1", "--strategy", "sequential"])
    assert code == ExitCode.ERROR
    assert "gate worker M1 sequential failed" in caplog.text


def test_main_records_one_candidate_trial(capsys: pytest.CaptureFixture[str]) -> None:
    key = TrialKey(task="a", fault_plan="tool-malformed-30", seed=1, trial=0)
    argv = ["--factory", "fake_worker_factory:make", "--change", "M16", "--overrides", '{"competence": 0.1}']
    assert main([*argv, "--trial", msgspec.json.encode(key).decode()]) == ExitCode.OK
    record = msgspec.json.decode(capsys.readouterr().out, type=TrialRecord)
    assert (record.key, record.outcome.verdict) == (key, Verdict.FAIL)
    assert main([*argv, "--trial", '{"task": "a"}']) == ExitCode.ERROR
    assert "not a trial key" in capsys.readouterr().err


async def test_an_errored_trial_is_not_a_recording() -> None:
    import fake_worker_factory

    def broken(spec: WorkerSpec) -> object:
        deps = fake_worker_factory.make(spec)
        deps.executor = FakeExecutor(live=lambda agent, key: errored())
        return deps

    key = TrialKey(task="a", fault_plan="clean", seed=1, trial=2)
    with pytest.raises(GateError, match="a/clean/t2 errored"):
        await record_trial(WorkerSpec("M1", None, {}), key, broken)
    with pytest.raises(ConfigError, match="needs a strategy"):
        await run_worker(WorkerSpec("M1", None, {}), broken)
