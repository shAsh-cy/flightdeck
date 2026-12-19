"""Settings, keys and pair classification."""

from __future__ import annotations

import math
from collections import Counter

import pytest
from gate_fakes import diverged, duplicate, errored, fail, false_confirmation, ok
from hypothesis import given, settings
from hypothesis import strategies as st

from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.config import GateConfig
from flightdeck.contracts.errors import ConfigError
from flightdeck.contracts.results import Strategy
from flightdeck.gate.errors import ForbiddenModeError
from flightdeck.gate.factory import build_strategy
from flightdeck.gate.fixed import FixedN
from flightdeck.gate.impact import SequentialImpact
from flightdeck.gate.keys import gate_keys, sampling_order, strata
from flightdeck.gate.pairs import PairKind, classify, safety_regressed
from flightdeck.gate.result import contract_no_regression, contract_sprt
from flightdeck.gate.sequential import Sequential
from flightdeck.gate.settings import GateSettings


@pytest.mark.parametrize("mode", [Mode.EXPLORE, Mode.RECORD])
def test_the_gate_refuses_explore_and_record(mode: Mode) -> None:
    with pytest.raises(ForbiddenModeError) as info:
        GateSettings(mode=mode)
    assert isinstance(info.value, ConfigError)
    with pytest.raises(ForbiddenModeError):
        GateSettings.from_config(GateConfig(), mode=mode)


@pytest.mark.parametrize("mode", [Mode.REPLAY, Mode.REPLAY_THEN_LIVE])
@pytest.mark.parametrize("strategy", list(Strategy))
def test_every_strategy_accepts_the_gate_modes(mode: Mode, strategy: Strategy) -> None:
    built = build_strategy(strategy, GateSettings(mode=mode))
    assert built.strategy is strategy


def test_factory_builds_each_class() -> None:
    settings = GateSettings(mode=Mode.REPLAY)
    assert isinstance(build_strategy(Strategy.FIXED_N, settings), FixedN)
    assert isinstance(build_strategy(Strategy.SEQUENTIAL, settings), Sequential)
    assert isinstance(build_strategy(Strategy.SEQUENTIAL_IMPACT, settings), SequentialImpact)


def test_settings_from_config_copy_every_parameter() -> None:
    config = GateConfig(
        alpha=0.01, beta=0.1, min_effect=0.3, reference_success=0.7, budget_trials=50, fixed_n=4, seed=11
    )
    s = GateSettings.from_config(config, mode=Mode.REPLAY_THEN_LIVE, simulated=True)
    assert (s.alpha, s.beta, s.min_effect) == (0.01, 0.1, 0.3)
    assert (s.budget_trials, s.fixed_n, s.seed, s.simulated) == (50, 4, 11, True)
    # reference_success no longer sizes q1: the worst case over baseline rates does.
    assert s.test().discordant.q1 == pytest.approx(1.3**2 / (1.3**2 + 0.7**2))
    assert s.test().no_regression.accept_ok == pytest.approx(math.log(10.0))


def test_gate_keys_cover_tasks_by_plans_by_trials() -> None:
    keys = gate_keys(["a", "b"], ["clean", "mixed-30"], seed=7, trials=2)
    assert [(k.trial, k.fault_plan, k.task) for k in keys] == [
        (0, "clean", "a"),
        (0, "clean", "b"),
        (0, "mixed-30", "a"),
        (0, "mixed-30", "b"),
        (1, "clean", "a"),
        (1, "clean", "b"),
        (1, "mixed-30", "a"),
        (1, "mixed-30", "b"),
    ]
    assert all(k.seed == 7 for k in keys)
    assert strata(keys) == {("a", "clean"), ("b", "clean"), ("a", "mixed-30"), ("b", "mixed-30")}


@settings(max_examples=100, deadline=None)
@given(
    tasks=st.integers(min_value=1, max_value=12),
    plans=st.integers(min_value=1, max_value=3),
    trials=st.integers(min_value=1, max_value=4),
    seed=st.integers(min_value=0, max_value=2**32),
)
def test_sampling_order_visits_each_stratum_once_per_round(tasks, plans, trials, seed) -> None:
    keys = gate_keys([f"t{i}" for i in range(tasks)], [f"p{j}" for j in range(plans)], seed=1, trials=trials)
    order = sampling_order(keys, seed=seed)
    width = tasks * plans
    assert sorted(order, key=repr) == sorted(keys, key=repr)
    for t in range(trials):
        block = order[t * width : (t + 1) * width]
        assert {k.trial for k in block} == {t}
        assert strata(block) == strata(keys)
    # Deterministic for a seed, and independent of the order keys are given in.
    assert sampling_order(tuple(reversed(keys)), seed=seed) == order


def test_sampling_order_depends_on_the_seed_and_the_round() -> None:
    keys = gate_keys([f"t{i}" for i in range(24)], ["clean", "mixed-30"], seed=1, trials=2)
    first, second = sampling_order(keys, seed=1), sampling_order(keys, seed=2)
    assert first != second
    assert [(k.task, k.fault_plan) for k in first[:48]] != [(k.task, k.fault_plan) for k in first[48:]]
    # The old fixed order put all 24 clean keys first; a shuffled first half has both plans.
    assert {k.fault_plan for k in first[:24]} == {"clean", "mixed-30"}


def test_sampling_order_is_a_uniform_permutation() -> None:
    # Fisher-Yates over three strata: each of the 6 orders should get about 1/6 of
    # 6000 seeds. 6 sigma of a binomial(6000, 1/6) count is about 173.
    keys = gate_keys(["a", "b", "c"], ["p"], seed=0, trials=1)
    counts = Counter(tuple(k.task for k in sampling_order(keys, seed=seed)) for seed in range(6000))
    assert len(counts) == 6
    assert all(abs(n - 1000) < 173 for n in counts.values())


@pytest.mark.parametrize(
    ("baseline", "candidate", "kind"),
    [
        (ok, ok, PairKind.CONCORDANT),
        (fail, fail, PairKind.CONCORDANT),
        (ok, fail, PairKind.REGRESSION),
        (fail, ok, PairKind.IMPROVEMENT),
        (ok, errored, PairKind.ERRORED),
        (errored, ok, PairKind.ERRORED),
        (diverged, errored, PairKind.ERRORED),
        (ok, diverged, PairKind.DIVERGED),
        (diverged, fail, PairKind.DIVERGED),
        (ok, duplicate, PairKind.REGRESSION),
    ],
)
def test_classify(baseline, candidate, kind) -> None:
    assert classify(baseline(), candidate()) is kind


def test_safety_is_relative_to_the_baseline() -> None:
    assert safety_regressed(ok(), duplicate())
    assert safety_regressed(fail(), false_confirmation())
    assert not safety_regressed(duplicate(), duplicate())
    assert not safety_regressed(false_confirmation(), false_confirmation())
    assert safety_regressed(false_confirmation(), duplicate())
    assert not safety_regressed(duplicate(), ok())
    assert not safety_regressed(errored(), duplicate())


def test_contract_states_of_none() -> None:
    assert contract_sprt(None) is None
    assert contract_no_regression(None) is None
