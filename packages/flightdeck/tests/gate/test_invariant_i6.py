"""I6: the gate never returns pass without a complete replay match for every
affected task or a completed sequential test at the stated error rates, and
budget exhaustion is inconclusive, never pass. A sequential pass also needs
coverage: every (task, fault plan) stratum under test has a counted pair.

Executors are arbitrary: every (agent, key) outcome, whether the baseline is
recorded, and whether each key replays clean are drawn by Hypothesis.
"""

from __future__ import annotations

import asyncio

from gate_fakes import BASE, CAND, OUTCOMES, FakeExecutor
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.ports import TrialKey
from flightdeck.contracts.results import Decision, GateResult, Strategy
from flightdeck.gate.factory import build_strategy
from flightdeck.gate.impact import COMPLETE_REPLAY_MATCH
from flightdeck.gate.keys import gate_keys, strata
from flightdeck.gate.pairs import PairKind, classify
from flightdeck.gate.settings import GateSettings
from flightdeck.stats.decision import TestDecision
from flightdeck.stats.signtest import fixed_sample_test

outcome_names = st.sampled_from(sorted(OUTCOMES))
plain = st.sampled_from(["ok", "fail"])


@st.composite
def worlds(
    draw: st.DrawFn, min_tasks: int = 1, min_trials: int = 1
) -> tuple[FakeExecutor, tuple[TrialKey, ...], GateSettings, dict[TrialKey, bool]]:
    """Regimes so every route to a decision is exercised: arbitrary outcomes (errors,
    divergence, safety events), plain pass/fail outcomes (the SPRT and the sign test
    reach both bounds), fully recorded clean replays (the replay route), and a
    candidate that mostly mirrors the baseline (the no-regression route)."""
    tasks = [f"t{i}" for i in range(draw(st.integers(min_tasks, 6)))]
    plans = ["clean", "mixed-30"][: draw(st.integers(1, 2))]
    keys = gate_keys(tasks, plans, seed=1, trials=draw(st.integers(min_trials, 8)))
    outcomes = draw(st.sampled_from([outcome_names, plain]))
    live = {(agent, k): draw(outcomes) for k in keys for agent in ("baseline", "candidate")}
    replayed = draw(st.booleans())
    stored = {k: draw(plain if replayed else st.one_of(st.none(), outcomes)) for k in keys}
    clean = {k: replayed or draw(st.booleans()) for k in keys}
    regime = draw(st.sampled_from(["free", "mirror", "degraded"]))
    for k in keys:
        # Mirror: the candidate reproduces the baseline's effective outcome on most
        # keys (the no-regression route). Degraded: it mostly fails (the SPRT's
        # upper bound). Free: outcomes stay as drawn.
        if regime != "free" and draw(st.integers(0, 9)) > 0:
            live[("candidate", k)] = (stored[k] or live[("baseline", k)]) if regime == "mirror" else "fail"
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


def _tested_strata(strategy: Strategy, proven: dict[TrialKey, bool]) -> frozenset[tuple[str, str]]:
    """Every stratum for Sequential; for SequentialImpact, those of the affected tasks."""
    affected = {k.task for k, v in proven.items() if not v}
    keys = [k for k in proven if strategy is Strategy.SEQUENTIAL or k.task in affected]
    return strata(keys)


def _counted_strata(executor: FakeExecutor) -> frozenset[tuple[str, str]]:
    """Strata with a candidate run whose pair entered the tests (not excluded by I5)."""
    counted = set()
    for agent, key in executor.runs:
        baseline = executor.stored(BASE, key) or executor.live(BASE, key)
        kind = classify(baseline, executor.live(CAND, key))
        if agent == CAND and kind not in {PairKind.ERRORED, PairKind.DIVERGED}:
            counted.add((key.task, key.fault_plan))
    return frozenset(counted)


def _every_task_proven(proven: dict[TrialKey, bool]) -> bool:
    tasks = {k.task for k in proven}
    return all(all(v for k, v in proven.items() if k.task == t) for t in tasks)


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(worlds(), st.sampled_from([Strategy.SEQUENTIAL, Strategy.SEQUENTIAL_IMPACT]))
def test_sequential_strategies_never_pass_without_proof(world, strategy: Strategy) -> None:
    result = _decide(strategy, world)
    gate, proven = world[2], world[3]
    sprt, noreg = result.sprt, result.no_regression
    replay_match = result.reason.startswith(COMPLETE_REPLAY_MATCH)
    sprt_accepted = sprt is not None and sprt.llr <= sprt.lower
    noreg_accepted = noreg is not None and noreg.llr >= noreg.accept_ok
    if result.decision is Decision.PASS:
        assert sprt_accepted or noreg_accepted or (replay_match and _every_task_proven(proven))
        assert not result.safety.regressed
    if result.decision is Decision.PASS and not replay_match:
        tested = _tested_strata(strategy, proven)
        assert tested <= _counted_strata(world[0])
        assert result.trials >= len(tested)
    if noreg is not None:
        assert noreg.pairs == result.trials - result.errored_trials - result.diverged_trials
    if replay_match:
        assert strategy is Strategy.SEQUENTIAL_IMPACT
        assert result.tasks_replayed_clean == result.tasks_total
    assert result.trials <= gate.budget_trials
    undecided = sprt is not None and sprt.lower < sprt.llr < sprt.upper and not noreg_accepted
    if result.trials == gate.budget_trials and undecided and not result.safety.regressed:
        assert result.decision is Decision.INCONCLUSIVE
    if result.decision is Decision.REGRESSION:
        assert result.safety.regressed or (sprt is not None and sprt.llr >= sprt.upper)


@settings(max_examples=50, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.one_of(worlds(), worlds(min_tasks=6, min_trials=8)))
def test_fixed_n_passes_only_when_the_regression_rate_is_bounded(world) -> None:
    result = _decide(Strategy.FIXED_N, world)
    gate = world[2]
    assert result.sprt is not None
    assert result.no_regression is not None
    test = fixed_sample_test(
        result.sprt.regressions,
        result.sprt.improvements,
        result.no_regression.pairs,
        alpha=gate.alpha,
        beta=gate.beta,
        min_effect=gate.min_effect,
    )
    if result.decision is Decision.PASS:
        assert test.decision is TestDecision.NO_REGRESSION
        assert test.sign.p_value > gate.alpha
        assert test.upper_bound < gate.min_effect
        assert not result.safety.regressed
    if result.decision is Decision.REGRESSION:
        assert result.safety.regressed or test.sign.p_value <= gate.alpha
    assert result.decision is not Decision.ERROR
