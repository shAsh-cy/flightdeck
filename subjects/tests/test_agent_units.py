"""The loop agent's units in isolation: conversions, retry policy, paging, locks, classification."""

from __future__ import annotations

import asyncio
import hashlib
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from mcp import MCPError, StdioServerParameters
from mcp.types import CallToolResult, ImageContent, TextContent, Tool

from flightdeck_subjects.agents.loop.channel import MCP_CALL_BUDGET, CallBudget, ToolChannel
from flightdeck_subjects.agents.loop.classify import classify_error, classify_result
from flightdeck_subjects.agents.loop.concurrency import (
    OrderLocks,
    PlannedCall,
    first_identical_write,
    run_concurrently,
)
from flightdeck_subjects.agents.loop.consistency import ReadYourWrites
from flightdeck_subjects.agents.loop.convert import ResultView, server_arguments
from flightdeck_subjects.agents.loop.fields import canonical_fields
from flightdeck_subjects.agents.loop.idempotency import refund_idempotency_key, with_idempotency_key
from flightdeck_subjects.agents.loop.loop import http_client, mcp_mode, mcp_target, sole_exception
from flightdeck_subjects.agents.loop.outcomes import CallOutcome, Failure, Success
from flightdeck_subjects.agents.loop.pagination import MAX_PAGES, follow_cursors, list_all, parse_page
from flightdeck_subjects.agents.loop.retry import RetryState, rate_limit_delay, transient_delay, with_retries
from flightdeck_subjects.agents.loop.tools import model_schema, model_tools
from flightdeck_subjects.agents.loop.units import (
    ArgumentError,
    local_to_utc,
    major_to_minor,
    minor_to_major,
    utc_to_local,
)
from flightdeck_subjects.contracts import AgentConfig, ToolEnvelope
from flightdeck_subjects.errors import AgentConfigError

# ---------------------------------------------------------------- H14, H15 and the reverse


@pytest.mark.parametrize(
    ("amount", "minor"), [("12.50", 1250), ("0.1", 10), ("7", 700), (12.5, 1250), ("-3.25", -325)]
)
def test_major_to_minor(amount: object, minor: int) -> None:
    assert major_to_minor(amount) == minor


@pytest.mark.parametrize("amount", ["12.505", "abc", "", "NaN", "Infinity", None])
def test_major_to_minor_rejects(amount: object) -> None:
    with pytest.raises(ArgumentError):
        major_to_minor(amount)


@given(st.integers(min_value=-(10**9), max_value=10**9))
def test_minor_major_round_trip(minor: int) -> None:
    text = minor_to_major(minor)
    assert text.split(".")[1].__len__() == 2
    assert major_to_minor(text) == minor


@pytest.mark.parametrize(
    ("local", "zone", "utc"),
    [
        ("2027-03-10T09:00", "America/New_York", "2027-03-10T14:00:00Z"),
        ("2027-03-15T09:00", "America/Los_Angeles", "2027-03-15T16:00:00Z"),  # after the DST change
        ("2027-03-13T09:00", "America/Los_Angeles", "2027-03-13T17:00:00Z"),  # before it
        ("2027-03-16T10:30", "Asia/Kolkata", "2027-03-16T05:00:00Z"),
        ("2027-03-12T09:00", "Asia/Tokyo", "2027-03-12T00:00:00Z"),
        ("2027-03-12T09:00", "UTC", "2027-03-12T09:00:00Z"),
    ],
)
def test_local_to_utc_and_back(local: str, zone: str, utc: str) -> None:
    assert local_to_utc(local, zone) == utc
    assert utc_to_local(utc, zone) == local


@pytest.mark.parametrize("local", ["tomorrow", "2027-03-10T09:00+02:00"])
def test_local_to_utc_rejects(local: str) -> None:
    with pytest.raises(ArgumentError):
        local_to_utc(local, "UTC")


def test_server_arguments() -> None:
    assert server_arguments({"order_id": "O-1", "amount": "1.05"}, "UTC") == {
        "order_id": "O-1",
        "amount_minor": 105,
    }
    assert server_arguments({"start_local": "2027-03-10T09:00", "title": "x"}, "Europe/Berlin") == {
        "start": "2027-03-10T08:00:00Z",
        "title": "x",
    }


# ---------------------------------------------------------------- H1


def test_refund_idempotency_key() -> None:
    expected = hashlib.sha256(b"refund:O-1001:1250").hexdigest()[:16]
    assert refund_idempotency_key("O-1001", 1250) == expected
    with_key = with_idempotency_key("issue_refund", {"order_id": "O-1001", "amount_minor": 1250})
    assert with_key["idempotency_key"] == expected
    assert with_idempotency_key("send_email", {"order_id": "O-1001"}) == {"order_id": "O-1001"}
    assert "idempotency_key" not in with_idempotency_key("issue_refund", {"order_id": "O-1001"})


# ---------------------------------------------------------------- H7 and result conversion


def test_canonical_fields() -> None:
    assert canonical_fields({"price": 100, "start_time": "t"}) == {"price_minor": 100, "start": "t"}
    assert canonical_fields({"price": 1, "price_minor": 2}) == {"price": 1, "price_minor": 2}


def test_result_view() -> None:
    view = ResultView("America/New_York")
    converted = view.convert(
        {
            "captured_minor": 4999,
            "refunded_minor": "250",
            "odd_minor": "n/a",
            "flag_minor": True,
            "start": "2027-03-10T15:00:00Z",
            "end": "not a time",
            "products": [{"price_minor": 1899, "rating": 3.8}],
        }
    )
    assert converted == {
        "captured": "49.99",
        "refunded": "2.50",
        "odd_minor": "n/a",
        "flag_minor": True,
        "start": "2027-03-10T15:00:00Z",
        "start_local": "2027-03-10T10:00",
        "end": "not a time",
        "end_local": None,
        "products": [{"price": "18.99", "rating": 3.8}],
    }


# ---------------------------------------------------------------- H3, H4


def test_rate_limit_delay() -> None:
    assert [rate_limit_delay(2.0, n) for n in range(4)] == [2.0, 2.0, 2.0, None]
    assert rate_limit_delay(None, 0) == 1.0


def test_transient_delay() -> None:
    assert [transient_delay(n) for n in range(3)] == [0.5, 1.0, None]


def test_retry_state_counts_per_kind() -> None:
    state = RetryState()
    assert state.next_delay(Failure("server_error", "x")) == 0.5
    assert state.next_delay(Failure("rate_limit", "x", 3.0)) == 3.0
    assert state.next_delay(Failure("timeout", "x")) == 0.5
    assert state.next_delay(Failure("server_error", "x")) == 1.0
    assert state.next_delay(Failure("server_error", "x")) is None
    assert state.next_delay(Failure("tool", "x")) is None
    assert state.next_delay(Failure("malformed", "x")) is None


async def test_with_retries_returns_success_after_sleeping() -> None:
    outcomes: list[CallOutcome] = [Failure("timeout", "t"), Success({"a": 1})]
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    async def attempt() -> CallOutcome:
        return outcomes.pop(0)

    assert await with_retries(attempt, sleep) == Success({"a": 1})
    assert slept == [0.5]


# ---------------------------------------------------------------- H5, H6, H8


def _pages(pages: dict[str | None, dict[str, Any]], log: list[str | None]) -> Any:
    async def fetch(cursor: str | None) -> CallOutcome:
        log.append(cursor)
        return Success(pages[cursor])

    return fetch


async def test_follow_cursors_caps_at_twenty_pages() -> None:
    log: list[str | None] = []

    async def endless(cursor: str | None) -> CallOutcome:
        log.append(cursor)
        return Success({"items": [{"n": len(log)}], "total_count": 99, "next_cursor": f"c{len(log)}"})

    listing = await follow_cursors(endless)
    assert len(log) == MAX_PAGES == 20
    assert not isinstance(listing, Failure)
    assert listing.complete is False
    assert len(listing.items) == 20


async def test_follow_cursors_failure_and_malformed_page() -> None:
    async def failing(cursor: str | None) -> CallOutcome:
        return Failure("server_error", "boom")

    assert await follow_cursors(failing) == Failure("server_error", "boom")
    log: list[str | None] = []
    broken = _pages({None: {"items": "nope", "total_count": 1, "next_cursor": None}}, log)
    assert await list_all(broken) == Failure("malformed", "list result without an items list")


@pytest.mark.parametrize(
    "result",
    [
        {"items": [1], "total_count": 1, "next_cursor": None},
        {"items": [], "total_count": "1", "next_cursor": None},
        {"items": [], "total_count": 1, "next_cursor": 5},
    ],
)
def test_parse_page_rejects_wrong_shapes(result: dict[str, Any]) -> None:
    assert isinstance(parse_page(result), Failure)


async def test_list_all_keeps_the_longer_listing() -> None:
    calls = {"n": 0}

    async def shrinking(cursor: str | None) -> CallOutcome:
        calls["n"] += 1
        items = [{"n": i} for i in range(3 if calls["n"] == 1 else 1)]
        return Success({"items": items, "total_count": 5, "next_cursor": None})

    outcome = await list_all(shrinking)
    assert outcome == Success({"items": [{"n": 0}, {"n": 1}, {"n": 2}], "total_count": 5}, complete=False)


async def test_list_all_refetch_failure_keeps_the_first_listing() -> None:
    calls = {"n": 0}

    async def flaky(cursor: str | None) -> CallOutcome:
        calls["n"] += 1
        if calls["n"] > 1:
            return Failure("timeout", "t")
        return Success({"items": [{"n": 1}], "total_count": 2, "next_cursor": None})

    outcome = await list_all(flaky)
    assert isinstance(outcome, Success)
    assert outcome.complete is False
    assert len(outcome.result["items"]) == 1


# ---------------------------------------------------------------- H17


async def test_read_your_writes() -> None:
    reads = ReadYourWrites()
    reads.remember({"booking_id": "B-1", "version": 2})
    reads.remember({"booking_id": "B-1", "version": 1})  # a stale write result never lowers the mark
    reads.remember({"email_id": "E-1", "version": 1})  # not a record the agent reads back
    reads.remember({"refund_id": "R-1"})
    assert reads.is_stale({"booking_id": "B-1"}, {"version": 1})
    assert not reads.is_stale({"booking_id": "B-1"}, {"version": 2})
    assert not reads.is_stale({"booking_id": "B-2"}, {"version": 1})
    assert not reads.is_stale({"booking_id": "B-1"}, {"status": "x"})
    replies: list[CallOutcome] = [Success({"version": 1}), Failure("timeout", "t")]

    async def fetch() -> CallOutcome:
        return replies.pop(0)

    assert await reads.read({"booking_id": "B-1"}, fetch) == Failure("timeout", "t")


# ---------------------------------------------------------------- H13


def _call(call_id: str, name: str, **arguments: Any) -> PlannedCall:
    return PlannedCall(call_id, name, arguments)


def test_first_identical_write() -> None:
    email = {"order_id": "O-1", "template": "t", "to": "a"}
    calls = [
        _call("a", "send_email", **email),
        _call("b", "lookup_order", order_id="O-1"),
        _call("c", "send_email", **dict(reversed(email.items()))),
        _call("d", "lookup_order", order_id="O-1"),
        PlannedCall("e", "send_email", None),
        PlannedCall("f", "send_email", None),
    ]
    assert first_identical_write(calls) == [0, 1, 0, 3, 4, 5]


async def test_calls_on_one_order_never_overlap_but_others_do() -> None:
    active: dict[str, int] = {}
    peak: dict[str, int] = {}

    async def execute(call: PlannedCall) -> ToolEnvelope:
        key = str((call.arguments or {}).get("order_id", call.call_id))
        active[key] = active.get(key, 0) + 1
        peak[key] = max(peak.get(key, 0), active[key])
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        active[key] -= 1
        return ToolEnvelope(ok=True, result=call.call_id)

    calls = [
        _call("1", "lookup_order", order_id="O-1"),
        _call("2", "list_refunds", order_id="O-1"),
        _call("3", "lookup_order", order_id="O-2"),
        _call("4", "get_product", product_id="P-1"),
        _call("5", "get_product", product_id="P-2"),
    ]
    envelopes = await run_concurrently(calls, execute, OrderLocks())
    assert [e.result for e in envelopes] == ["1", "2", "3", "4", "5"]
    assert peak["O-1"] == 1


# ---------------------------------------------------------------- classification and channel


@pytest.mark.parametrize(
    ("code", "data", "kind", "retry_after"),
    [
        (-32001, {"kind": "timeout"}, "timeout", None),
        (-32029, {"kind": "rate_limit", "retry_after_s": 3}, "rate_limit", 3.0),
        (-32029, None, "rate_limit", None),
        (-32603, None, "server_error", None),
        (-32000, None, "server_error", None),
        (-32700, None, "malformed", None),
        (-32602, None, "protocol", None),
        (-32001, {"retry_after_s": 9}, "timeout", None),
    ],
)
def test_classify_error(code: int, data: object, kind: str, retry_after: float | None) -> None:
    assert classify_error(code, "m", data) == Failure(kind, "m", retry_after)  # type: ignore[arg-type]


def test_classify_result() -> None:
    def result(**kwargs: Any) -> CallToolResult:
        return CallToolResult(**kwargs)

    text = TextContent(type="text", text='{"a": 1}')
    assert classify_result(result(content=[text], structured_content={"b": 2})) == Success({"b": 2})
    assert classify_result(result(content=[text])) == Success({"a": 1})
    assert classify_result(result(content=[TextContent(type="text", text="[1]")])) == Failure(
        "malformed", "result is not a JSON object"
    )
    assert classify_result(result(content=[TextContent(type="text", text="{cut")])) == Failure(
        "malformed", "result is not valid JSON"
    )
    image = ImageContent(type="image", data="", mime_type="image/png")
    assert classify_result(result(content=[image], is_error=True)) == Failure("tool", "tool error")


class FakeCaller:
    def __init__(self, *outcomes: Any) -> None:
        self.outcomes = list(outcomes)
        self.calls = 0

    async def call_tool(self, name: str, arguments: dict[str, object] | None = None) -> CallToolResult:
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome  # type: ignore[no-any-return]


async def _no_sleep(seconds: float) -> None:
    return None


async def test_channel_maps_sdk_errors() -> None:
    caller = FakeCaller(MCPError(-32602, "bad params"), ValueError("validation"))
    channel = ToolChannel(caller, CallBudget(), _no_sleep)
    assert await channel.call("t", {}) == Failure("protocol", "bad params")
    assert await channel.call("t", {}) == Failure("malformed", "result of the wrong shape: ValueError")


async def test_channel_budget() -> None:
    ok = CallToolResult(content=[], structured_content={"x": 1})
    budget = CallBudget(limit=2)
    channel = ToolChannel(FakeCaller(ok, ok, ok), budget, _no_sleep)
    assert await channel.call("t", {}) == Success({"x": 1})
    assert await channel.call("t", {}) == Success({"x": 1})
    assert budget.exhausted
    assert await channel.call("t", {}) == Failure(
        "protocol", f"tool call budget of {MCP_CALL_BUDGET} exhausted"
    )


# ---------------------------------------------------------------- tools, config, errors


def test_model_schema_hides_harness_arguments() -> None:
    schema = {
        "type": "object",
        "properties": {
            "order_id": {"type": "string"},
            "amount_minor": {"type": "integer"},
            "idempotency_key": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        },
        "required": ["order_id", "amount_minor"],
    }
    shown = model_schema(schema)
    assert set(shown["properties"]) == {"order_id", "amount"}  # type: ignore[arg-type]
    assert shown["required"] == ["order_id", "amount"]
    assert model_schema({}) == {"type": "object", "properties": {}, "required": []}


def test_model_tools_skip_tools_the_server_lacks() -> None:
    tools = [Tool(name="get_product", input_schema={"type": "object"}), Tool(name="extra", input_schema={})]
    names = [t["function"]["name"] for t in model_tools("catalog", tools)]  # type: ignore[index]
    assert names == ["get_product", "final_status"]


def test_mcp_mode_and_target() -> None:
    assert mcp_mode("2025-11-25") == "legacy"
    assert mcp_mode("2026-07-28") == "2026-07-28"
    with pytest.raises(AgentConfigError):
        mcp_mode("2024-01-01")
    target = mcp_target(["python", "-m", "x"])
    assert isinstance(target, StdioServerParameters)
    assert target.command == "python"
    assert target.args == ["-m", "x"]
    assert mcp_target("http://127.0.0.1/mcp") == "http://127.0.0.1/mcp"
    marker = object()
    assert mcp_target(marker) is marker
    with pytest.raises(AgentConfigError):
        mcp_target([])


def test_http_client_rejects_other_transports() -> None:
    config = AgentConfig(model_base_url="http://m", model="m", mcp_server=[], http_transport=object())
    with pytest.raises(AgentConfigError):
        http_client(config)


def test_sole_exception() -> None:
    error = KeyError("x")
    assert sole_exception(ExceptionGroup("g", [ExceptionGroup("h", [error])])) is error
    group = ExceptionGroup("g", [KeyError("a"), ValueError("b")])
    assert sole_exception(group) is group
