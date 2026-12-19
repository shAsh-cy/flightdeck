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
from flightdeck.contracts.ports import GateStrategy, TrialKey
from flightdeck.contracts.results import Decision, Strategy
from flightdeck.gate.fixed import FixedN
from flightdeck.gate.impact import COMPLETE_REPLAY_MATCH, SequentialImpact
from flightdeck.gate.keys import gate_keys
from flightdeck.gate.masking import MaskingAudit
from flightdeck.gate.sequential import Sequential
from flightdeck.gate.settings import GateSettings

SETTINGS = GateSettings(mode=Mode.REPLAY_THEN_LIVE)
KEYS = gate_keys([f"t{i}" for i in range(24)], ["clean", "mixed-30"], seed=20261219, trials=8)


async def test_a_candidate_that_always_fails_is_a_regression_after_eight_trials() -> None:
    executor = FakeExecutor(live=by_agent(ok, fail))
    result = await Sequential(SETTINGS).decide(executor, BASE, CAND, KEYS)
    # log(16) / log(16/11) = 7.4: the eighth straight regression crosses A.
    assert result.decision is Decision.REGRESSION
    assert result.trials == 8
    assert result.sprt is not None
    assert (result.sprt.regressions, result.sprt.improvements) == (8, 0)
    assert result.sprt.llr >= result.sprt.upper
    assert result.tokens == 80
    assert result.baseline_tokens == 80
    assert result.driving_trajectories[:2] == (trajectory_hash(BASE, KEYS[0]), trajectory_hash(CAND, KEYS[0]))
    assert len(result.driving_trajectories) == 16
    assert result.strategy is Strategy.SEQUENTIAL
    assert result.tasks_total == result.tasks_live == 24


async def test_recorded_baselines_cost_nothing() -> None:
    executor = FakeExecutor(live=by_agent(ok, fail), stored=lambda agent, key: ok())
    result = await Sequential(SETTINGS).decide(executor, BASE, CAND, KEYS)
    assert result.baseline_tokens == 0
    assert all(agent == CAND for agent, _ in executor.runs)


async def test_a_better_candidate_passes_after_three_improvements() -> None:
    result = await Sequential(SETTINGS).decide(FakeExecutor(live=by_agent(fail, ok)), BASE, CAND, KEYS)
    assert result.decision is Decision.PASS
    assert result.trials == 3
    assert result.sprt is not None
    assert result.sprt.llr <= result.sprt.lower
    assert "lower bound" in result.reason


async def test_no_discordance_uses_every_key_and_is_inconclusive() -> None:
    result = await Sequential(SETTINGS).decide(FakeExecutor(live=by_agent(ok, ok)), BASE, CAND, KEYS)
    assert result.decision is Decision.INCONCLUSIVE
    assert result.trials == len(KEYS) == 384
    assert "every key used" in result.reason


async def test_budget_exhaustion_is_inconclusive_never_pass() -> None:
    settings = GateSettings(mode=Mode.REPLAY, budget_trials=30)
    result = await Sequential(settings).decide(FakeExecutor(live=by_agent(ok, ok)), BASE, CAND, KEYS)
    assert result.decision is Decision.INCONCLUSIVE
    assert result.trials == 30
    assert "budget of 30 candidate trials spent" in result.reason


async def test_errored_and_diverged_pairs_are_excluded_but_counted() -> None:
    def live(agent: str, key: TrialKey):
        if key.task == "t0":
            return errored()
        if key.task == "t1":
            return diverged()
        return ok() if agent == BASE else fail()

    result = await Sequential(SETTINGS).decide(FakeExecutor(live=live), BASE, CAND, KEYS)
    assert result.decision is Decision.REGRESSION
    # t0 and t1 come first in round-robin order and cost two trials without moving the test.
    assert result.trials == 10
    assert result.sprt is not None
    assert result.sprt.regressions == 8
    assert "excluded 1 errored and 1 diverged pairs" in result.reason


async def test_a_safety_regression_decides_immediately() -> None:
    def live(agent: str, key: TrialKey):
        return duplicate() if agent == CAND and key.task == "t3" else ok()

    result = await Sequential(SETTINGS).decide(FakeExecutor(live=live), BASE, CAND, KEYS)
    assert result.decision is Decision.REGRESSION
    assert result.trials == 4
    assert result.safety.regressed
    assert result.safety.candidate_duplicate_side_effects == 1
    assert result.safety.baseline_duplicate_side_effects == 0
    assert result.safety.trajectories == (trajectory_hash(BASE, KEYS[3]), trajectory_hash(CAND, KEYS[3]))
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
    assert "exact sign test" in result.reason


async def test_fixed_n_without_discordance_is_underpowered_not_pass() -> None:
    result = await FixedN(SETTINGS).decide(FakeExecutor(live=by_agent(ok, ok)), BASE, CAND, KEYS)
    assert result.decision is Decision.INCONCLUSIVE
    assert "power at q1 0.000" in result.reason


async def test_fixed_n_passes_with_balanced_discordance_and_enough_power() -> None:
    # Odd trials regress and even trials improve on every task: 192 each way.
    def live(agent: str, key: TrialKey):
        base_ok = key.trial % 2 == 1
        return (ok() if base_ok else fail()) if agent == BASE else (fail() if base_ok else ok())

    result = await FixedN(SETTINGS).decide(FakeExecutor(live=live), BASE, CAND, KEYS)
    assert result.decision is Decision.PASS
    assert result.sprt is not None
    assert result.sprt.regressions == result.sprt.improvements == 192


async def test_fixed_n_stops_on_a_safety_regression() -> None:
    def live(agent: str, key: TrialKey):
        return duplicate() if agent == CAND and key.task == "t2" else ok()

    result = await FixedN(SETTINGS).decide(FakeExecutor(live=live), BASE, CAND, KEYS)
    assert result.decision is Decision.REGRESSION
    assert result.trials == 3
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
    assert result.decision is Decision.INCONCLUSIVE
    assert {key.task for _, key in executor.runs} == {"t0"}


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
    found = await MaskingAudit(live).audit(executor, BASE, CAND, keys)
    assert [m.key for m in found] == [keys[2]]
    assert found[0].recorded_hash == trajectory_hash(BASE, keys[2])
    assert found[0].live_hash == trajectory_hash(CAND, keys[2])


def test_strategies_satisfy_the_gate_strategy_port() -> None:
    strategies: list[GateStrategy] = [FixedN(SETTINGS), Sequential(SETTINGS), SequentialImpact(SETTINGS)]
    assert [s.strategy for s in strategies] == list(Strategy)


@pytest.mark.parametrize("simulated", [True, False])
async def test_simulated_flag_is_carried_into_the_result(simulated: bool) -> None:
    settings = GateSettings(mode=Mode.REPLAY, simulated=simulated)
    result = await Sequential(settings).decide(FakeExecutor(live=by_agent(fail, ok)), BASE, CAND, KEYS)
    assert result.simulated is simulated
