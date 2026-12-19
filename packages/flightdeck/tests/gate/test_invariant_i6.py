"""I6: the gate never returns pass without a complete replay match for every
affected task or a completed sequential test at the stated error rates, and
budget exhaustion is inconclusive, never pass.

Executors are arbitrary: every (agent, key) outcome, whether the baseline is
recorded, and whether each key replays clean are drawn by Hypothesis.
"""

from __future__ import annotations

import asyncio

from gate_fakes import BASE, OUTCOMES, FakeExecutor
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.ports import TrialKey
from flightdeck.contracts.results import Decision, GateResult, Strategy
from flightdeck.gate.factory import build_strategy
from flightdeck.gate.impact import COMPLETE_REPLAY_MATCH
from flightdeck.gate.keys import gate_keys
from flightdeck.gate.settings import GateSettings
from flightdeck.stats.decision import TestDecision
from flightdeck.stats.signtest import sign_test

outcome_names = st.sampled_from(sorted(OUTCOMES))
plain = st.sampled_from(["ok", "fail"])


@st.composite
def worlds(
    draw: st.DrawFn, min_tasks: int = 1, min_trials: int = 1
) -> tuple[FakeExecutor, tuple[TrialKey, ...], GateSettings, dict[TrialKey, bool]]:
    """Three regimes so every route to a decision is exercised: arbitrary outcomes
    (errors, divergence, safety events), plain pass/fail outcomes (the SPRT and the
    sign test reach both bounds), and fully recorded clean replays (the replay route)."""
    tasks = [f"t{i}" for i in range(draw(st.integers(min_tasks, 6)))]
    plans = ["clean", "mixed-30"][: draw(st.integers(1, 2))]
    keys = gate_keys(tasks, plans, seed=1, trials=draw(st.integers(min_trials, 8)))
    outcomes = draw(st.sampled_from([outcome_names, plain]))
    live = {(agent, k): draw(outcomes) for k in keys for agent in ("baseline", "candidate")}
    replayed = draw(st.booleans())
    stored = {k: draw(plain if replayed else st.one_of(st.none(), outcomes)) for k in keys}
    clean = {k: replayed or draw(st.booleans()) for k in keys}
    budget = draw(st.integers(1, 2 * len(keys)))
    gate = GateSettings(
        mode=Mode.REPLAY_THEN_LIVE, budget_trials=budget, fixed_n=draw(st.integers(min_trials, 8))
    )
    executor = FakeExecutor(
        live=lambda agent, key: OUTCOMES[live[(agent, key)]](),
        stored=lambda agent, key: OUTCOMES[name]() if agent == BASE and (name := stored[key]) else None,
        clean=lambda key: clean[key],
    )
    proven = {k: stored[k] is not None and clean[k] for k in keys}
    return executor, keys, gate, proven


def _decide(
    strategy: Strategy, world: tuple[FakeExecutor, tuple[TrialKey, ...], GateSettings, dict]
) -> GateResult:
    executor, keys, gate, _ = world
    return asyncio.run(build_strategy(strategy, gate).decide(executor, "baseline", "candidate", keys))


def _every_task_proven(proven: dict[TrialKey, bool]) -> bool:
    tasks = {k.task for k in proven}
    return all(all(v for k, v in proven.items() if k.task == t) for t in tasks)


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(worlds(), st.sampled_from([Strategy.SEQUENTIAL, Strategy.SEQUENTIAL_IMPACT]))
def test_sequential_strategies_never_pass_without_proof(world, strategy: Strategy) -> None:
    result = _decide(strategy, world)
    gate, proven = world[2], world[3]
    sprt = result.sprt
    replay_match = result.reason.startswith(COMPLETE_REPLAY_MATCH)
    if result.decision is Decision.PASS:
        accepted = sprt is not None and sprt.llr <= sprt.lower
        assert accepted or (replay_match and _every_task_proven(proven))
        assert not result.safety.regressed
    if replay_match:
        assert strategy is Strategy.SEQUENTIAL_IMPACT
        assert result.tasks_replayed_clean == result.tasks_total
    assert result.trials <= gate.budget_trials
    undecided = sprt is not None and sprt.lower < sprt.llr < sprt.upper
    if result.trials == gate.budget_trials and undecided and not result.safety.regressed:
        assert result.decision is Decision.INCONCLUSIVE
    if result.decision is Decision.REGRESSION:
        assert result.safety.regressed or (sprt is not None and sprt.llr >= sprt.upper)


@settings(max_examples=70, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.one_of(worlds(), worlds(min_tasks=6, min_trials=8)))
def test_fixed_n_passes_only_on_a_powered_non_rejection(world) -> None:
    result = _decide(Strategy.FIXED_N, world)
    gate = world[2]
    assert result.sprt is not None
    test = sign_test(
        result.sprt.regressions, result.sprt.improvements, alpha=gate.alpha, beta=gate.beta, q1=result.sprt.q1
    )
    if result.decision is Decision.PASS:
        assert test.decision is TestDecision.NO_REGRESSION
        assert test.power >= 1 - gate.beta
        assert not result.safety.regressed
    if result.decision is Decision.REGRESSION:
        assert result.safety.regressed or test.p_value <= gate.alpha
    assert result.decision is not Decision.ERROR
