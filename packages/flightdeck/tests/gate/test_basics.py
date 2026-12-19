"""Settings, keys and pair classification."""

from __future__ import annotations

import math

import pytest
from gate_fakes import diverged, duplicate, errored, fail, false_confirmation, ok

from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.config import GateConfig
from flightdeck.contracts.errors import ConfigError
from flightdeck.contracts.ports import TrialKey
from flightdeck.contracts.results import Strategy
from flightdeck.gate.errors import ForbiddenModeError
from flightdeck.gate.factory import build_strategy
from flightdeck.gate.fixed import FixedN
from flightdeck.gate.impact import SequentialImpact
from flightdeck.gate.keys import gate_keys, round_robin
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
        alpha=0.01, beta=0.1, min_effect=0.3, reference_success=0.7, budget_trials=50, fixed_n=4
    )
    s = GateSettings.from_config(config, mode=Mode.REPLAY_THEN_LIVE, simulated=True)
    assert (s.alpha, s.beta, s.min_effect) == (0.01, 0.1, 0.3)
    assert (s.budget_trials, s.fixed_n, s.simulated) == (50, 4, True)
    # reference_success no longer sizes q1: the worst case over baseline rates does.
    assert s.test().discordant.q1 == pytest.approx(1.3**2 / (1.3**2 + 0.7**2))
    assert s.test().no_regression.accept_ok == pytest.approx(math.log(10.0))


def test_gate_keys_are_round_robin_with_trial_outermost() -> None:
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
    assert round_robin(sorted(keys, key=lambda k: -k.trial)) == keys
    assert round_robin(keys) == keys


def test_round_robin_keeps_first_appearance_order_of_tasks() -> None:
    keys = [TrialKey(task=t, fault_plan="p", seed=1, trial=i) for i in (1, 0) for t in ("z", "a")]
    assert [(k.trial, k.task) for k in round_robin(keys)] == [(0, "z"), (0, "a"), (1, "z"), (1, "a")]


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
