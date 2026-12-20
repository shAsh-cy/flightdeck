"""Behaviour of the three strategies against fake executors."""

from __future__ import annotations

import pytest
from gate_fakes import (
    BASE,
    CAND,
    FakeExecutor,
    by_agent,
    diverged,
    duplicate,
    errored,
    fail,
    ok,
    trajectory_hash,
)

from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.errors import ConfigError
from flightdeck.contracts.ports import GateStrategy, TrialKey
from flightdeck.contracts.results import Decision, Strategy
from flightdeck.gate.fixed import FixedN
from flightdeck.gate.impact import COMPLETE_REPLAY_MATCH, SequentialImpact
from flightdeck.gate.keys import gate_keys, sampling_order
from flightdeck.gate.masking import MaskingAudit
from flightdeck.gate.sequential import Sequential
from flightdeck.gate.settings import GateSettings

SETTINGS = GateSettings(mode=Mode.REPLAY_THEN_LIVE)
KEYS = gate_keys([f"t{i}" for i in range(24)], ["clean", "mixed-30"], seed=20261219, trials=8)
ORDER = sampling_order(KEYS, seed=SETTINGS.seed)
ROUND = 48  # one full round: 24 tasks x 2 fault plans


def first_position(task: str, order=ORDER) -> int:
    return next(n for n, key in enumerate(order) if key.task == task)


async def test_a_candidate_that_always_fails_is_a_regression_after_seventeen_trials() -> None:
    executor = FakeExecutor(live=by_agent(ok, fail))
    result = await Sequential(SETTINGS).decide(executor, BASE, CAND, KEYS)
    # log(20) / log(1.2) = 16.4: the seventeenth straight regression crosses A. A
    # regression is never deferred, so it stops well inside the first round.
    assert result.decision is Decision.REGRESSION
    assert result.trials == 17
    assert result.sprt is not None
    assert (result.sprt.regressions, result.sprt.improvements) == (17, 0)
    assert result.sprt.llr >= result.sprt.upper
    assert result.no_regression is not None
    assert (result.no_regression.pairs, result.no_regression.regressions) == (17, 17)
    assert result.tokens == 170
    assert result.baseline_tokens == 170
    assert result.driving_trajectories[:2] == (
        trajectory_hash(BASE, ORDER[0]),
        trajectory_hash(CAND, ORDER[0]),
    )
    assert len(result.driving_trajectories) == 34
    assert [key for _, key in executor.runs[1::2]] == list(ORDER[:17])
    assert (result.errored_trials, result.diverged_trials, result.audit_trials) == (0, 0, 0)
    assert result.strategy is Strategy.SEQUENTIAL
    assert result.tasks_total == result.tasks_live == 24


async def test_recorded_baselines_cost_nothing() -> None:
    executor = FakeExecutor(live=by_agent(ok, fail), stored=lambda agent, key: ok())
    result = await Sequential(SETTINGS).decide(executor, BASE, CAND, KEYS)
    assert result.baseline_tokens == 0
    assert all(agent == CAND for agent, _ in executor.runs)


async def test_a_better_candidate_passes_only_after_a_full_round() -> None:
    # Eight improvements cross B, but the pass waits until every task has been
    # tried under every fault plan.
    result = await Sequential(SETTINGS).decide(FakeExecutor(live=by_agent(fail, ok)), BASE, CAND, KEYS)
    assert result.decision is Decision.PASS
    assert result.trials == ROUND
    assert result.sprt is not None
    assert result.sprt.llr <= result.sprt.lower
    assert "lower bound" in result.reason
    assert "first met after 8 candidate trials" in result.reason


@pytest.mark.parametrize("outcome", [ok, fail])
async def test_an_unchanged_candidate_passes_by_the_no_regression_test(outcome) -> None:
    # No discordant pairs: the SPRT never moves, but ten pairs without a
    # regression give log(5) / log(0.95 / 0.8) = 9.4 and the second test accepts.
    # The pass is deferred to the end of the first round.
    executor = FakeExecutor(live=by_agent(outcome, outcome))
    result = await Sequential(SETTINGS).decide(executor, BASE, CAND, KEYS)
    assert result.decision is Decision.PASS
    assert result.trials == ROUND
    assert {(key.task, key.fault_plan) for _, key in executor.runs} == {(k.task, k.fault_plan) for k in KEYS}
    assert "first met after 10 candidate trials" in result.reason
    assert result.no_regression is not None
    assert result.no_regression.llr >= result.no_regression.accept_ok
    assert result.sprt is not None
    assert result.sprt.llr == 0.0
    assert result.reason.startswith("no-regression test accepted")


async def test_budget_exhaustion_is_inconclusive_never_pass() -> None:
    settings = GateSettings(mode=Mode.REPLAY, budget_trials=9)
    result = await Sequential(settings).decide(FakeExecutor(live=by_agent(ok, ok)), BASE, CAND, KEYS)
    assert result.decision is Decision.INCONCLUSIVE
    assert result.trials == 9
    assert "budget of 9 candidate trials spent" in result.reason


async def test_an_accept_before_coverage_is_recorded_but_does_not_pass() -> None:
    settings = GateSettings(mode=Mode.REPLAY, budget_trials=ROUND - 1)
    result = await Sequential(settings).decide(FakeExecutor(live=by_agent(ok, ok)), BASE, CAND, KEYS)
    assert result.decision is Decision.INCONCLUSIVE
    assert result.no_regression is not None
    assert result.no_regression.llr >= result.no_regression.accept_ok
    assert result.reason.endswith("; 1 of 48 task and fault plan strata untested")


async def test_a_change_seen_only_under_faults_is_caught() -> None:
    # The flaw this order fixes: a fixed order ran every task clean first, and the
    # no-regression test passed before any faulted trial.
    def live(agent: str, key: TrialKey):
        return fail() if agent == CAND and key.fault_plan == "mixed-30" else ok()

    result = await Sequential(SETTINGS).decide(FakeExecutor(live=live), BASE, CAND, KEYS)
    assert result.decision is Decision.REGRESSION


async def test_running_out_of_keys_is_inconclusive() -> None:
    result = await Sequential(SETTINGS).decide(FakeExecutor(live=by_agent(ok, ok)), BASE, CAND, KEYS[:6])
    assert result.decision is Decision.INCONCLUSIVE
    assert "every key used (6 candidate trials)" in result.reason


async def test_errored_and_diverged_pairs_are_excluded_but_counted() -> None:
    def live(agent: str, key: TrialKey):
        if key.task == "t0":
            return errored()
        if key.task == "t1":
            return diverged()
        return ok() if agent == BASE else fail()

    result = await Sequential(SETTINGS).decide(FakeExecutor(live=live), BASE, CAND, KEYS)
    assert result.decision is Decision.REGRESSION
    # t0 and t1 keys cost a trial each without moving either test.
    used = ORDER[: result.trials]
    excluded = [key for key in used if key.task in {"t0", "t1"}]
    assert result.trials - len(excluded) == 17
    assert used[-1].task not in {"t0", "t1"}
    assert result.sprt is not None
    assert result.sprt.regressions == 17
    assert result.no_regression is not None
    assert result.no_regression.pairs == 17
    assert result.errored_trials == sum(key.task == "t0" for key in excluded)
    assert result.diverged_trials == sum(key.task == "t1" for key in excluded)
    assert "excluded" not in result.reason


def _crashes_on_half(agent: str, key: TrialKey):
    """The candidate errors on half the keys, in every round, and matches the baseline
    on the rest. Every stratum still gets counted pairs within two rounds."""
    if agent == CAND and (int(key.task[1:]) + key.trial) % 2 == 1:
        return errored()
    return ok()


async def test_a_candidate_that_errors_on_half_the_keys_cannot_pass() -> None:
    result = await Sequential(SETTINGS).decide(FakeExecutor(live=_crashes_on_half), BASE, CAND, KEYS)
    assert result.decision is Decision.INCONCLUSIVE
    assert result.errored_trials > 0.1 * result.trials
    assert "excluded" in result.reason
    assert "above the bound of 10%" in result.reason


async def test_fixed_n_refuses_a_pass_with_too_many_excluded_pairs() -> None:
    result = await FixedN(SETTINGS).decide(FakeExecutor(live=_crashes_on_half), BASE, CAND, KEYS)
    assert result.decision is Decision.INCONCLUSIVE
    assert result.errored_trials == 192
    assert "192 of 384 candidate trials were excluded" in result.reason


async def test_a_few_excluded_pairs_do_not_block_a_pass() -> None:
    def live(agent: str, key: TrialKey):
        return errored() if agent == CAND and key == ORDER[3] else ok()

    result = await Sequential(SETTINGS).decide(FakeExecutor(live=live), BASE, CAND, KEYS)
    assert result.decision is Decision.PASS
    assert result.errored_trials == 1


def test_the_exclusion_bound_is_validated() -> None:
    with pytest.raises(ConfigError, match="max_excluded_fraction"):
        GateSettings(mode=Mode.REPLAY, max_excluded_fraction=1.0)


async def test_a_safety_regression_decides_immediately() -> None:
    def live(agent: str, key: TrialKey):
        return duplicate() if agent == CAND and key.task == "t3" else ok()

    result = await Sequential(SETTINGS).decide(FakeExecutor(live=live), BASE, CAND, KEYS)
    at = first_position("t3")
    assert result.decision is Decision.REGRESSION
    assert result.trials == at + 1
    assert result.safety.regressed
    assert result.safety.candidate_duplicate_side_effects == 1
    assert result.safety.baseline_duplicate_side_effects == 0
    assert result.safety.trajectories == (trajectory_hash(BASE, ORDER[at]), trajectory_hash(CAND, ORDER[at]))
    assert result.driving_trajectories == result.safety.trajectories
    assert result.reason.startswith("safety")


async def test_fixed_n_runs_every_key_below_n() -> None:
    settings = GateSettings(mode=Mode.REPLAY, fixed_n=3)
    executor = FakeExecutor(live=by_agent(ok, fail))
    result = await FixedN(settings).decide(executor, BASE, CAND, KEYS)
    assert result.trials == 24 * 2 * 3
    assert {key.trial for _, key in executor.runs} == {0, 1, 2}
    assert result.decision is Decision.REGRESSION
    assert result.strategy is Strategy.FIXED_N
    assert "sign test" in result.reason


async def test_fixed_n_passes_an_unchanged_candidate() -> None:
    result = await FixedN(SETTINGS).decide(FakeExecutor(live=by_agent(ok, ok)), BASE, CAND, KEYS)
    assert result.decision is Decision.PASS
    assert result.trials == 384
    # Zero regressions in 384 pairs: the 0.8 upper bound is 1 - 0.2^(1/384).
    assert f"upper bound {1 - 0.2 ** (1 / 384):.4f}" in result.reason
    assert result.no_regression is not None
    assert result.no_regression.pairs == 384


async def test_fixed_n_with_too_few_pairs_is_inconclusive() -> None:
    settings = GateSettings(mode=Mode.REPLAY, fixed_n=1)
    result = await FixedN(settings).decide(FakeExecutor(live=by_agent(ok, ok)), BASE, CAND, KEYS[:7])
    # 0.8^7 = 0.21: seven clean pairs cannot bound the regression rate below 0.2.
    assert result.decision is Decision.INCONCLUSIVE


async def test_fixed_n_balanced_discordance_neither_rejects_nor_passes() -> None:
    # Odd trials regress and even trials improve on every task: 192 each way. The sign
    # test does not reject, but half the pairs are regressions, so it cannot pass.
    def live(agent: str, key: TrialKey):
        base_ok = key.trial % 2 == 1
        return (ok() if base_ok else fail()) if agent == BASE else (fail() if base_ok else ok())

    result = await FixedN(SETTINGS).decide(FakeExecutor(live=live), BASE, CAND, KEYS)
    assert result.decision is Decision.INCONCLUSIVE
    assert result.sprt is not None
    assert result.sprt.regressions == result.sprt.improvements == 192


async def test_fixed_n_stops_on_a_safety_regression() -> None:
    def live(agent: str, key: TrialKey):
        return duplicate() if agent == CAND and key.task == "t2" else ok()

    result = await FixedN(SETTINGS).decide(FakeExecutor(live=live), BASE, CAND, KEYS)
    assert result.decision is Decision.REGRESSION
    assert result.trials == first_position("t2") + 1
    assert result.safety.regressed


async def test_impact_complete_replay_match_costs_nothing() -> None:
    executor = FakeExecutor(live=by_agent(ok, fail), stored=lambda agent, key: ok(), clean=lambda key: True)
    result = await SequentialImpact(SETTINGS).decide(executor, BASE, CAND, KEYS)
    assert result.decision is Decision.PASS
    assert result.reason.startswith(COMPLETE_REPLAY_MATCH)
    assert (result.trials, result.tokens, result.tasks_replayed_clean, result.tasks_live) == (0, 0, 24, 0)
    assert result.sprt is None
    assert executor.runs == []
    assert len(executor.replays) == len(KEYS)


async def test_impact_runs_the_sprt_only_on_affected_tasks() -> None:
    executor = FakeExecutor(
        live=by_agent(ok, fail),
        stored=lambda agent, key: ok(),
        clean=lambda key: key.task not in {"t5", "t9"},
    )
    result = await SequentialImpact(SETTINGS).decide(executor, BASE, CAND, KEYS)
    assert result.decision is Decision.REGRESSION
    assert {key.task for _, key in executor.runs} == {"t5", "t9"}
    assert (result.tasks_replayed_clean, result.tasks_live, result.tasks_total) == (22, 2, 24)
    assert result.reason.startswith("22 of 24 tasks replayed clean; sprt crossed the upper bound")
    assert result.strategy is Strategy.SEQUENTIAL_IMPACT


async def test_a_task_without_a_recording_is_never_proven_clean() -> None:
    executor = FakeExecutor(
        live=by_agent(ok, ok),
        stored=lambda agent, key: None if (key.task, key.trial) == ("t0", 7) else ok(),
        clean=lambda key: True,
    )
    result = await SequentialImpact(SETTINGS).decide(executor, BASE, CAND, KEYS)
    assert result.tasks_replayed_clean == 23
    assert result.decision is Decision.PASS
    assert result.trials == 10
    assert {key.task for _, key in executor.runs} == {"t0"}
    assert result.reason.startswith("23 of 24 tasks replayed clean; no-regression test accepted")


class _LiveRunner:
    def __init__(self, executor: FakeExecutor, changed: set[str]) -> None:
        self.executor = executor
        self.changed = changed
        self.calls: list[TrialKey] = []

    async def run_live(self, agent: str, key: TrialKey):
        self.calls.append(key)
        return await self.executor.run(BASE if key.task not in self.changed else agent, key)


async def test_masking_audit_turns_a_masked_task_live_and_reports_it() -> None:
    executor = FakeExecutor(live=by_agent(ok, ok), stored=lambda agent, key: ok(), clean=lambda key: True)
    live = _LiveRunner(FakeExecutor(live=by_agent(ok, ok)), changed={"t4"})
    result = await SequentialImpact(SETTINGS, MaskingAudit(live)).decide(executor, BASE, CAND, KEYS)
    assert result.masked
    assert result.tasks_replayed_clean == 23
    assert {key.task for _, key in executor.runs} == {"t4"}
    assert len(live.calls) == len(KEYS)
    assert result.audit_trials == len(KEYS)
    assert result.trials == 10


async def test_masking_audit_without_differences_keeps_the_replay_pass() -> None:
    executor = FakeExecutor(live=by_agent(ok, ok), stored=lambda agent, key: ok(), clean=lambda key: True)
    live = _LiveRunner(FakeExecutor(live=by_agent(ok, ok)), changed=set())
    result = await SequentialImpact(SETTINGS, MaskingAudit(live)).decide(executor, BASE, CAND, KEYS)
    assert not result.masked
    assert result.decision is Decision.PASS


async def test_masking_audit_skips_errored_and_unrecorded_keys() -> None:
    keys = KEYS[:4]
    executor = FakeExecutor(live=by_agent(ok, ok), stored=lambda agent, key: None if key == keys[0] else ok())
    live = _LiveRunner(
        FakeExecutor(live=lambda agent, key: errored() if key == keys[1] else ok()), changed={"t1", "t2"}
    )
    report = await MaskingAudit(live).audit(executor, BASE, CAND, keys)
    found = report.masked
    assert [m.key for m in found] == [keys[2]]
    assert found[0].recorded_hash == trajectory_hash(BASE, keys[2])
    assert found[0].live_hash == trajectory_hash(CAND, keys[2])
    assert report.trials == 3


def test_strategies_satisfy_the_gate_strategy_port() -> None:
    strategies: list[GateStrategy] = [FixedN(SETTINGS), Sequential(SETTINGS), SequentialImpact(SETTINGS)]
    assert [s.strategy for s in strategies] == list(Strategy)


@pytest.mark.parametrize("simulated", [True, False])
async def test_simulated_flag_is_carried_into_the_result(simulated: bool) -> None:
    settings = GateSettings(mode=Mode.REPLAY, simulated=simulated)
    result = await Sequential(settings).decide(FakeExecutor(live=by_agent(fail, ok)), BASE, CAND, KEYS)
    assert result.simulated is simulated
