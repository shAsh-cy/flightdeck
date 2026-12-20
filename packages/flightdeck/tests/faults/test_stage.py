"""The fault stage: targets, ordinals, Fail versus transform, persistence, windows, history."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from flightdeck.canonical.clock import VirtualClock
from flightdeck.contracts.faultplan import FaultPlan, FaultRule, Persistence
from flightdeck.faults.schedule import SeededSchedule
from flightdeck.faults.stage import FaultStage, ServedExchange
from flightdeck_core.types import (
    FORWARD,
    Channel,
    Context,
    Direction,
    Era,
    Fail,
    Forward,
    Frame,
    FrameKind,
    InjectedFault,
    Interceptor,
)


@dataclass
class ScriptedSchedule:
    """Returns the scripted fault for (target, ordinal, attempt) and records every question."""

    faults: dict[tuple[str, int, int], tuple[str, dict[str, object], int]] = field(default_factory=dict)
    permanent_rules: frozenset[int] = frozenset()
    asked: list[tuple[str, int, int]] = field(default_factory=list)

    def decide(
        self, *, channel: Channel, target: str, ordinal: int, attempt: int, eligible: bool
    ) -> InjectedFault | None:
        assert eligible
        self.asked.append((target, ordinal, attempt))
        scripted = self.faults.get((target, ordinal, attempt))
        if scripted is None:
            return None
        operator, params, rule = scripted
        return InjectedFault(
            operator=operator,
            channel=channel,
            target=target,
            params=params,
            rule=rule,
            ordinal=ordinal,
            attempt=attempt,
        )

    def persistence(self, rule: int) -> Persistence:
        return Persistence.PERMANENT if rule in self.permanent_rules else Persistence.TRANSIENT


def ctx(key: str, occurrence: int = 0, channel: Channel = Channel.TOOL) -> Context:
    era = Era.MCP_2025_11_25 if channel is Channel.TOOL else Era.OPENAI_CHAT
    return Context(
        channel=channel,
        era=era,
        run_id="r",
        task_id="t",
        trial_index=0,
        step_index=0,
        virtual_time_ms=0,
        request_key=key,
        occurrence=occurrence,
    )


def call(
    name: str, arguments: dict[str, object] | None = None, rid: int = 1, method: str = "tools/call"
) -> Frame:
    body = {
        "jsonrpc": "2.0",
        "id": rid,
        "method": method,
        "params": {"name": name, "arguments": arguments or {}},
    }
    return Frame(
        channel=Channel.TOOL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.REQUEST,
        body=json.dumps(body).encode(),
        method=method,
    )


def ok(structured: dict[str, object], rid: int = 1) -> Frame:
    body = {"jsonrpc": "2.0", "id": rid, "result": {"content": [], "structuredContent": structured}}
    return Frame(
        channel=Channel.TOOL,
        direction=Direction.TO_CLIENT,
        kind=FrameKind.RESPONSE,
        body=json.dumps(body).encode(),
    )


def stage(schedule: ScriptedSchedule, clock: VirtualClock | None = None, *tools: str) -> FaultStage:
    return FaultStage(
        schedule, clock or VirtualClock(), Channel.TOOL, tools or ("search_products", "issue_refund")
    )


async def test_stage_is_an_interceptor_and_ignores_non_calls() -> None:
    schedule = ScriptedSchedule()
    s = stage(schedule)
    assert isinstance(s, Interceptor)
    listing = call("search_products", method="tools/list")
    assert await s.on_request(ctx("k"), listing) is FORWARD
    response = ok({})
    assert await s.on_response(ctx("k"), listing, response) is response
    garbage = Frame(
        channel=Channel.TOOL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.UNKNOWN,
        body=b"[",
        method="tools/call",
    )
    assert await s.on_request(ctx("g"), garbage) is FORWARD
    assert schedule.asked == []


async def test_ineligible_tools_are_never_asked_about() -> None:
    schedule = ScriptedSchedule()
    s = stage(schedule)
    assert await s.on_request(ctx("k"), call("lookup_order")) is FORWARD
    assert schedule.asked == []


async def test_ordinal_counts_distinct_keys_per_target_and_attempt_is_occurrence() -> None:
    schedule = ScriptedSchedule()
    s = stage(schedule)
    for key, occurrence, name in [
        ("k1", 0, "search_products"),
        ("k2", 0, "search_products"),
        ("k1", 1, "search_products"),
        ("r1", 0, "issue_refund"),
        ("k3", 0, "search_products"),
        ("r1", 1, "issue_refund"),
    ]:
        assert isinstance(await s.on_request(ctx(key, occurrence), call(name)), Forward)
    assert schedule.asked == [
        ("search_products", 0, 0),
        ("search_products", 1, 0),
        ("search_products", 0, 1),
        ("issue_refund", 0, 0),
        ("search_products", 2, 0),
        ("issue_refund", 0, 1),
    ]


async def test_pre_commit_fault_fails_the_request() -> None:
    schedule = ScriptedSchedule({("issue_refund", 0, 0): ("timeout_before_commit", {}, 0)})
    decision = await stage(schedule).on_request(ctx("r"), call("issue_refund"))
    assert isinstance(decision, Fail)
    assert (decision.fault.operator, decision.fault.target) == ("timeout_before_commit", "issue_refund")


async def test_post_commit_fault_transforms_the_response_and_is_recorded() -> None:
    schedule = ScriptedSchedule({("search_products", 0, 0): ("truncate", {"mode": "items"}, 0)})
    s = stage(schedule)
    request = call("search_products")
    assert await s.on_request(ctx("k"), request) is FORWARD
    response = ok({"items": [1, 2, 3, 4], "total_count": 4, "next_cursor": None})
    out = await s.on_response(ctx("k"), request, response)
    assert json.loads(out.body)["result"]["structuredContent"]["items"] == [1, 2]
    assert [f.operator for f in out.faults] == ["truncate"]
    assert response.faults == ()


async def test_operator_that_does_not_apply_is_not_recorded_or_made_permanent() -> None:
    schedule = ScriptedSchedule(
        {("search_products", 0, 0): ("drop_cursor", {"mode": "remove"}, 0)}, permanent_rules=frozenset({0})
    )
    s = stage(schedule)
    request = call("search_products")
    await s.on_request(ctx("k"), request)
    response = ok({"items": [], "total_count": 0, "next_cursor": None})
    assert await s.on_response(ctx("k"), request, response) is response
    await s.on_request(ctx("k2"), call("search_products"))
    assert schedule.asked[-1] == ("search_products", 1, 0)


async def test_permanent_pre_commit_fault_repeats_for_the_target_only() -> None:
    schedule = ScriptedSchedule(
        {("issue_refund", 0, 0): ("server_error", {}, 4)}, permanent_rules=frozenset({4})
    )
    s = stage(schedule)
    assert isinstance(await s.on_request(ctx("r1"), call("issue_refund")), Fail)
    later = await s.on_request(ctx("r2"), call("issue_refund"))
    assert isinstance(later, Fail)
    assert (later.fault.operator, later.fault.rule, later.fault.ordinal, later.fault.attempt) == (
        "server_error",
        4,
        1,
        0,
    )
    retry = await s.on_request(ctx("r1", 1), call("issue_refund"))
    assert isinstance(retry, Fail)
    assert (retry.fault.ordinal, retry.fault.attempt) == (0, 1)
    assert await s.on_request(ctx("s1"), call("search_products")) is FORWARD
    assert schedule.asked == [("issue_refund", 0, 0), ("search_products", 0, 0)]


async def test_permanent_post_commit_fault_is_reapplied() -> None:
    schedule = ScriptedSchedule(
        {("search_products", 0, 0): ("drop_cursor", {"mode": "remove"}, 1)}, permanent_rules=frozenset({1})
    )
    s = stage(schedule)
    for index, key in enumerate(["k1", "k2"]):
        request = call("search_products")
        await s.on_request(ctx(key), request)
        out = await s.on_response(ctx(key), request, ok({"items": [1], "next_cursor": "c"}))
        assert json.loads(out.body)["result"]["structuredContent"]["next_cursor"] is None
        assert out.faults[0].ordinal == index
    assert len(schedule.asked) == 1


async def test_rate_limit_opens_a_window_on_virtual_time() -> None:
    clock = VirtualClock()
    schedule = ScriptedSchedule({("issue_refund", 0, 0): ("rate_limit", {"retry_after_s": 2}, 0)})
    s = stage(schedule, clock)
    assert isinstance(await s.on_request(ctx("r1"), call("issue_refund")), Fail)
    clock.advance(1999)
    inside = await s.on_request(ctx("r2"), call("issue_refund"))
    assert isinstance(inside, Fail)
    assert (inside.fault.operator, inside.fault.ordinal) == ("rate_limit", 1)
    assert await s.on_request(ctx("s"), call("search_products")) is FORWARD
    clock.advance(1)
    assert await s.on_request(ctx("r1", 1), call("issue_refund")) is FORWARD
    assert schedule.asked == [("issue_refund", 0, 0), ("search_products", 0, 0), ("issue_refund", 0, 1)]


async def test_default_retry_after_window_is_one_second() -> None:
    clock = VirtualClock()
    schedule = ScriptedSchedule({("issue_refund", 0, 0): ("rate_limit", {}, 0)})
    s = stage(schedule, clock)
    await s.on_request(ctx("r1"), call("issue_refund"))
    clock.advance(999)
    assert isinstance(await s.on_request(ctx("r1", 1), call("issue_refund")), Fail)


async def test_stale_read_uses_the_history_of_the_same_key() -> None:
    schedule = ScriptedSchedule({("search_products", 0, 1): ("stale_read", {}, 0)})
    s = stage(schedule)
    first, second = call("search_products", rid=1), call("search_products", rid=2)
    await s.on_request(ctx("k"), first)
    old = ok({"version": 1}, rid=1)
    assert await s.on_response(ctx("k"), first, old) is old
    await s.on_request(ctx("k", 1), second)
    out = await s.on_response(ctx("k", 1), second, ok({"version": 2}, rid=2))
    message = json.loads(out.body)
    assert (message["id"], message["result"]["structuredContent"]) == (2, {"version": 1})


async def test_latency_is_recorded_without_changing_bytes() -> None:
    clock = VirtualClock()
    schedule = ScriptedSchedule({("search_products", 0, 0): ("latency", {"min_ms": 10, "max_ms": 10}, 0)})
    s = stage(schedule, clock)
    request = call("search_products")
    await s.on_request(ctx("k"), request)
    response = ok({})
    out = await s.on_response(ctx("k"), request, response)
    assert out.body is response.body
    assert [f.operator for f in out.faults] == ["latency"]
    assert clock.now_ms() == 10


def model_request(body: bytes) -> Frame:
    return Frame(
        channel=Channel.MODEL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.REQUEST,
        body=body,
        method="POST /v1/chat/completions",
    )


async def test_model_channel_targets_the_model_id_and_is_always_eligible() -> None:
    schedule = ScriptedSchedule({("simulated-v1", 1, 0): ("timeout", {}, 0)})
    s = FaultStage(schedule, VirtualClock(), Channel.MODEL, ())
    body = b'{"model":"simulated-v1","messages":[]}'
    assert await s.on_request(ctx("m0", channel=Channel.MODEL), model_request(body)) is FORWARD
    decision = await s.on_request(ctx("m1", channel=Channel.MODEL), model_request(body))
    assert isinstance(decision, Fail)
    assert decision.fault.channel is Channel.MODEL
    assert await s.on_request(ctx("m2", channel=Channel.MODEL), model_request(b'{"messages":[]}')) is FORWARD
    assert len(schedule.asked) == 2


async def test_with_a_seeded_schedule_from_a_plan() -> None:
    plan = FaultPlan(
        id="p",
        rules=(
            FaultRule(
                channel=Channel.TOOL, operator="timeout_after_commit", probability=1.0, target="issue_refund"
            ),
        ),
    )
    schedule = SeededSchedule(plan, "0" * 64, seed=1, subject="refunds", task="refunds-01", trial=0)
    clock = VirtualClock()
    s = FaultStage(schedule, clock, Channel.TOOL, {"issue_refund"})
    request = call("issue_refund")
    assert await s.on_request(ctx("r"), request) is FORWARD
    out = await s.on_response(ctx("r"), request, ok({"refund_id": "R-0001"}))
    assert json.loads(out.body)["error"]["code"] == -32001
    assert clock.now_ms() == 30_000
    # transient: the identical retry passes untouched
    assert await s.on_request(ctx("r", 1), request) is FORWARD
    response = ok({"refund_id": "R-0001"})
    assert await s.on_response(ctx("r", 1), request, response) is response


def refund(index: int) -> tuple[str, Frame]:
    """The index-th distinct issue_refund request and its key."""
    return f"r{index}", call("issue_refund", {"order": index}, rid=index)


async def live_decisions(s: FaultStage, indices: range) -> list[str | None]:
    """Send each request live and return the operator it got (None: forwarded clean)."""
    decisions: list[str | None] = []
    for index in indices:
        key, request = refund(index)
        decision = await s.on_request(ctx(key), request)
        if isinstance(decision, Fail):
            decisions.append(decision.fault.operator)
            continue
        out = await s.on_response(ctx(key), request, ok({"n": index}, rid=index))
        decisions.append(out.faults[-1].operator if out.faults else None)
    return decisions


async def served_prefix(s: FaultStage, reference: FaultStage, count: int) -> None:
    """What replay serves for the first ``count`` requests: what ``reference`` recorded live."""
    for index in range(count):
        key, request = refund(index)
        decision = await reference.on_request(ctx(key), request)
        if isinstance(decision, Fail):
            response, faults = None, (decision.fault,)
        else:
            response = await reference.on_response(ctx(key), request, ok({"n": index}, rid=index))
            faults = response.faults
        served = ServedExchange(key=key, occurrence=0, request=request, response=response, faults=faults)
        s.observe_served(served)


async def test_a_branch_faces_the_faults_a_live_run_faces() -> None:
    # ADR 0004: the decision for a call depends on its ordinal per target, not on
    # whether earlier calls were replayed. Rule 3 fires at ordinal 2 and is permanent.
    faults = {("issue_refund", 2, 0): ("server_error", {}, 3)}
    live = stage(ScriptedSchedule(faults, permanent_rules=frozenset({3})))
    assert await live_decisions(live, range(5)) == [None, None, *["server_error"] * 3]

    for branch_at in (2, 3):
        reference = stage(ScriptedSchedule(faults, permanent_rules=frozenset({3})))
        schedule = ScriptedSchedule(faults, permanent_rules=frozenset({3}))
        branch = stage(schedule)
        await served_prefix(branch, reference, branch_at)
        expected = ["server_error"] * (5 - branch_at)
        assert await live_decisions(branch, range(branch_at, 5)) == expected, branch_at
        drawn = min(branch_at, 3)
        assert schedule.asked[:drawn] == [("issue_refund", i, 0) for i in range(drawn)]


async def test_a_served_prefix_keeps_rate_limit_windows_and_stale_read_history() -> None:
    clock = VirtualClock()
    schedule = ScriptedSchedule(
        {
            ("issue_refund", 0, 0): ("rate_limit", {"retry_after_s": 2}, 0),
            ("search_products", 0, 1): ("stale_read", {}, 1),
        }
    )
    s = stage(schedule, clock)
    limited = InjectedFault(operator="rate_limit", channel=Channel.TOOL, target="issue_refund", rule=0)
    s.observe_served(
        ServedExchange(key="r0", occurrence=0, request=call("issue_refund"), response=None, faults=(limited,))
    )
    first = ok({"version": 1}, rid=1)
    s.observe_served(
        ServedExchange(key="k", occurrence=0, request=call("search_products"), response=first, faults=())
    )
    inside = await s.on_request(ctx("r1"), call("issue_refund", {"x": 1}))
    assert isinstance(inside, Fail)
    assert inside.fault.operator == "rate_limit"
    again = call("search_products", rid=2)
    await s.on_request(ctx("k", 1), again)
    out = await s.on_response(ctx("k", 1), again, ok({"version": 2}, rid=2))
    assert json.loads(out.body)["result"]["structuredContent"] == {"version": 1}


async def test_served_requests_outside_the_fault_targets_change_nothing() -> None:
    schedule = ScriptedSchedule()
    s = stage(schedule)
    listing = call("search_products", method="tools/list")
    s.observe_served(ServedExchange(key="l", occurrence=0, request=listing, response=ok({}), faults=()))
    assert schedule.asked == []
