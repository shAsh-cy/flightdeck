"""The seeded schedule: persistence, target matching, rule order, I3 and plan fault rates."""

from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from flightdeck.contracts.faultplan import FaultPlan, FaultRule, Persistence
from flightdeck.faults.plan import load_plan
from flightdeck.faults.schedule import SeededSchedule, persistence_allows
from flightdeck_core.types import Channel, InjectedFault

ROOT = Path(__file__).resolve().parents[4]


def rule(**kwargs: object) -> FaultRule:
    base: dict[str, object] = {"channel": Channel.TOOL, "operator": "server_error", "probability": 1.0}
    base.update(kwargs)
    return FaultRule(**base)  # type: ignore[arg-type]


def schedule(*rules: FaultRule, trial: int = 0) -> SeededSchedule:
    return SeededSchedule(
        FaultPlan(id="p", rules=rules), "h" * 64, seed=1, subject="s", task="t", trial=trial
    )


def decide(
    sched: SeededSchedule,
    target: str = "a",
    ordinal: int = 0,
    attempt: int = 0,
    channel: Channel = Channel.TOOL,
) -> InjectedFault | None:
    return sched.decide(channel=channel, target=target, ordinal=ordinal, attempt=attempt, eligible=True)


@pytest.mark.parametrize(
    ("persistence", "period", "attempts_allowed"),
    [
        (Persistence.TRANSIENT, 2, [0]),
        (Persistence.INTERMITTENT, 2, [0, 2, 4]),
        (Persistence.INTERMITTENT, 3, [0, 3]),
        (Persistence.PERMANENT, 2, [0, 1, 2, 3, 4, 5]),
    ],
)
def test_persistence_is_decided_from_the_attempt(
    persistence: Persistence, period: int, attempts_allowed: list[int]
) -> None:
    r = rule(persistence=persistence, period=period)
    assert [a for a in range(6) if persistence_allows(r, a)] == attempts_allowed
    sched = schedule(r)
    assert [a for a in range(6) if decide(sched, attempt=a) is not None] == attempts_allowed


def test_fault_carries_its_coordinates() -> None:
    sched = schedule(
        rule(operator="latency", params={"min_ms": 1, "max_ms": 2}, persistence=Persistence.PERMANENT)
    )
    fault = decide(sched, target="issue_refund", ordinal=3, attempt=2)
    assert fault is not None
    assert (fault.operator, fault.channel, fault.target) == ("latency", Channel.TOOL, "issue_refund")
    assert (fault.rule, fault.ordinal, fault.attempt) == (0, 3, 2)
    assert fault.params == {"min_ms": 1, "max_ms": 2}
    assert 0.0 <= fault.draw < 1.0
    assert sched.persistence(0) is Persistence.PERMANENT


def test_target_channel_and_eligibility_must_match() -> None:
    sched = schedule(rule(target="issue_refund"))
    assert decide(sched, target="issue_refund") is not None
    assert decide(sched, target="lookup_order") is None
    assert decide(sched, target="issue_refund", channel=Channel.MODEL) is None
    assert (
        sched.decide(channel=Channel.TOOL, target="issue_refund", ordinal=0, attempt=0, eligible=False)
        is None
    )


def test_rules_are_tried_in_file_order_and_first_wins() -> None:
    sched = schedule(
        rule(operator="latency", probability=0.0),
        rule(operator="rate_limit", target="b"),
        rule(operator="timeout_before_commit"),
        rule(operator="server_error"),
    )
    first = decide(sched, target="a")
    assert first is not None
    assert (first.operator, first.rule) == ("timeout_before_commit", 2)
    second = decide(sched, target="b")
    assert second is not None
    assert (second.operator, second.rule) == ("rate_limit", 1)


def test_draws_differ_across_trials_and_ordinals() -> None:
    draws = set()
    for trial in range(3):
        sched = schedule(rule(probability=1.0), trial=trial)
        for ordinal in range(3):
            fault = decide(sched, ordinal=ordinal)
            assert fault is not None
            draws.add(fault.draw)
    assert len(draws) == 9


coordinates = st.lists(
    st.tuples(
        st.sampled_from(["issue_refund", "lookup_order", "book", "simulated-v1"]),
        st.integers(min_value=0, max_value=30),
        st.integers(min_value=0, max_value=4),
        st.sampled_from([Channel.TOOL, Channel.MODEL]),
    ),
    min_size=1,
    max_size=40,
)

MIXED = load_plan(ROOT / "faultplans" / "mixed-30.toml")


def mixed_schedule() -> SeededSchedule:
    return SeededSchedule(
        MIXED.plan, MIXED.plan_hash, seed=20261219, subject="refunds", task="refunds-01", trial=3
    )


@settings(max_examples=60, deadline=None)
@given(coords=coordinates, data=st.data())
def test_i3_decisions_do_not_depend_on_call_order_or_instance(
    coords: list[tuple[str, int, int, Channel]], data: st.DataObject
) -> None:
    first = mixed_schedule()
    forward = {c: decide(first, target=c[0], ordinal=c[1], attempt=c[2], channel=c[3]) for c in coords}
    shuffled = data.draw(st.permutations(coords))
    fresh = mixed_schedule()
    backward = {c: decide(fresh, target=c[0], ordinal=c[1], attempt=c[2], channel=c[3]) for c in shuffled}
    assert forward == backward


def rate(plan_name: str, channel: Channel, targets: tuple[str, ...], ordinals: int) -> float:
    loaded = load_plan(ROOT / "faultplans" / f"{plan_name}.toml")
    hits = total = 0
    for trial in range(5):
        sched = SeededSchedule(
            loaded.plan, loaded.plan_hash, seed=20261219, subject="s", task="t", trial=trial
        )
        for target in targets:
            for ordinal in range(ordinals):
                total += 1
                hits += decide(sched, target=target, ordinal=ordinal, channel=channel) is not None
    return hits / total


TOOLS = ("issue_refund", "lookup_order", "search_products", "book")


@pytest.mark.parametrize(
    ("plan_name", "channel", "p"),
    [
        ("mixed-10", Channel.TOOL, 0.1),
        ("mixed-10", Channel.MODEL, 0.1),
        ("mixed-30", Channel.TOOL, 0.3),
        ("mixed-30", Channel.MODEL, 0.3),
        ("clean", Channel.TOOL, 0.0),
        ("tool-drop_cursor-30", Channel.TOOL, 0.3),
        ("tool-drop_cursor-30", Channel.MODEL, 0.0),
        ("tool-latency-30", Channel.TOOL, 0.3),
        ("model-timeout-30", Channel.MODEL, 0.3),
    ],
)
def test_empirical_fault_rate_is_close_to_p(plan_name: str, channel: Channel, p: float) -> None:
    # 5 trials x 4 targets x 400 ordinals = 8000 first attempts: the binomial standard
    # error at p = 0.3 is about 0.005, so 0.02 is a four-sigma band.
    assert rate(plan_name, channel, TOOLS, 400) == pytest.approx(p, abs=0.02)


@pytest.mark.parametrize("plan_name", ["mixed-10", "mixed-30"])
def test_mixed_rules_use_the_per_rule_probability_formula(plan_name: str) -> None:
    loaded = load_plan(ROOT / "faultplans" / f"{plan_name}.toml")
    p = int(plan_name.split("-")[1]) / 100
    for channel in Channel:
        rules = [r for r in loaded.plan.rules if r.channel is channel]
        operators = {r.operator for r in rules}
        assert len(operators) == (10 if channel is Channel.TOOL else 5)
        for r in rules:
            assert r.probability == pytest.approx(1 - (1 - p) ** (1 / len(rules)), abs=1e-6)


def test_single_operator_plans_split_modes_into_rules() -> None:
    modes = {"malformed": 2, "truncate": 2, "drop_cursor": 2}
    for path in (ROOT / "faultplans").glob("tool-*-30.toml"):
        plan = load_plan(path).plan
        operator = path.stem.removeprefix("tool-").removesuffix("-30")
        assert {r.operator for r in plan.rules} == {operator}
        assert len(plan.rules) == modes.get(operator, 1)
        assert len({str(r.params.get("mode")) for r in plan.rules}) == len(plan.rules)


def test_drift_plan_maps_the_documented_fields() -> None:
    plan = load_plan(ROOT / "faultplans" / "tool-schema_drift-30.toml").plan
    assert plan.rules[0].params["renames"] == {
        "price_minor": "price",
        "captured_minor": "captured_amount",
        "start": "start_time",
        "end": "end_time",
    }
