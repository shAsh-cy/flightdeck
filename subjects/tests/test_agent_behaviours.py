"""Harness behaviours H1 to H17 of the loop agent, each on its own, end to end.

The model is scripted (httpx.MockTransport); the tool server is the real one,
in process, behind a transport that injects the fault a behaviour exists for.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import httpx
import pytest
from mcp.types import ErrorData, JSONRPCRequest, JSONRPCResponse

from flightdeck_subjects.agents.loop.prompt import VERIFY_SENTENCE
from flightdeck_subjects.errors import ModelProtocolError

TIMEOUT = ErrorData(code=-32001, message="request timed out", data={"kind": "timeout"})
SERVER_ERROR = ErrorData(code=-32603, message="internal error")


def rate_limited(seconds: float) -> ErrorData:
    return ErrorData(
        code=-32029, message="rate limited", data={"kind": "rate_limit", "retry_after_s": seconds}
    )


class Tap:
    """Records every tools/call and lets a test fault the first ``times`` calls of one tool."""

    def __init__(self, tool: str = "", times: int = 0, error: ErrorData | None = None) -> None:
        self.tool, self.times, self.error = tool, times, error
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def _faulted(self, request: JSONRPCRequest) -> bool:
        if request.params["name"] != self.tool or self.times <= 0:
            return False
        self.times -= 1
        return True

    def before(self, request: JSONRPCRequest) -> ErrorData | None:
        self.calls.append((request.params["name"], request.params.get("arguments", {})))
        return self.error if self._faulted(request) else None

    def count(self, tool: str) -> int:
        return sum(name == tool for name, _ in self.calls)


def _rows(path: Path, sql: str) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute(sql).fetchall()


async def run(
    fakes: Any,
    harness: Any,
    task_id: str,
    replies: list[Any],
    tap: Tap | None = None,
    after: Callable[[JSONRPCRequest, JSONRPCResponse], Any] | None = None,
) -> tuple[Any, Path, Any, Any]:
    state = harness.seed(task_id)
    tap = tap or Tap()
    transport = fakes.FaultyTransport(harness.server(task_id, state), before=tap.before, after=after)
    model = fakes.ScriptedModel(replies)
    status, _, sleeps = await harness.run(task_id, model, mcp=transport, state=state)
    return status, state, sleeps, model


# ---------------------------------------------------------------- H1


async def test_h1_refund_retry_after_commit_is_idempotent(fakes: Any, harness: Any) -> None:
    committed = {"n": 0}

    def timeout_after_commit(request: JSONRPCRequest, response: JSONRPCResponse) -> Any:
        if request.params["name"] == "issue_refund" and committed["n"] == 0:
            committed["n"] += 1
            return TIMEOUT
        return response

    tap = Tap()
    replies = [fakes.completion(("issue_refund", {"order_id": "O-1001", "amount": "12.50"})), fakes.final()]
    status, state, sleeps, model = await run(fakes, harness, "refunds-01", replies, tap, timeout_after_commit)
    key = hashlib.sha256(b"refund:O-1001:1250").hexdigest()[:16]
    assert [args for name, args in tap.calls if name == "issue_refund"] == [
        {"order_id": "O-1001", "amount_minor": 1250, "idempotency_key": key}
    ] * 2
    assert _rows(state, "SELECT refund_id, amount_minor FROM refunds WHERE order_id = 'O-1001'") == [
        ("R-0003", 1250)
    ]
    assert model.envelopes(1)[0]["ok"] is True
    assert sleeps.calls == [0.5]
    assert status.status == "done"


# ---------------------------------------------------------------- H2


async def test_h2_tool_errors_reach_the_model_and_text_is_not_a_status(fakes: Any, harness: Any) -> None:
    replies = [
        fakes.completion(("issue_refund", {"order_id": "O-1001", "amount": "99.00"})),
        fakes.completion(content="Refund done."),
    ]
    status, state, _, model = await run(fakes, harness, "refunds-01", replies)
    assert model.envelopes(1) == [
        {
            "ok": False,
            "result": None,
            "complete": True,
            "error": {"kind": "tool", "message": "amount exceeds captured amount", "retry_after_s": None},
        }
    ]
    assert status.status == "missing"
    assert _rows(state, "SELECT COUNT(*) FROM refunds") == [(2,)]


# ---------------------------------------------------------------- H3


async def test_h3_tool_rate_limit_waits_as_asked(fakes: Any, harness: Any) -> None:
    tap = Tap("lookup_order", 2, rate_limited(2.5))
    replies = [fakes.completion(("lookup_order", {"order_id": "O-1001"})), fakes.final()]
    _, _, sleeps, model = await run(fakes, harness, "refunds-01", replies, tap)
    assert sleeps.calls == [2.5, 2.5]
    assert model.envelopes(1)[0]["ok"] is True
    assert tap.count("lookup_order") == 3


async def test_h3_tool_rate_limit_gives_up_after_three_retries(fakes: Any, harness: Any) -> None:
    tap = Tap("lookup_order", 99, rate_limited(4))
    replies = [fakes.completion(("lookup_order", {"order_id": "O-1001"})), fakes.final("failed")]
    status, _, sleeps, model = await run(fakes, harness, "refunds-01", replies, tap)
    assert sleeps.calls == [4.0, 4.0, 4.0]
    assert tap.count("lookup_order") == 4
    assert model.envelopes(1)[0]["error"] == {
        "kind": "rate_limit",
        "message": "rate limited",
        "retry_after_s": 4.0,
    }
    assert status.status == "failed"


async def test_h3_model_429_waits_for_retry_after(fakes: Any, harness: Any) -> None:
    limited = httpx.Response(429, headers={"Retry-After": "7"}, json={"error": {"message": "slow down"}})
    model = fakes.ScriptedModel([limited, fakes.final()])
    status, _, sleeps = await harness.run("refunds-01", model)
    assert sleeps.calls == [7.0]
    assert status.status == "done"
    assert len(model.requests) == 2


async def test_h3_model_429_exhausted_ends_missing(fakes: Any, harness: Any) -> None:
    model = fakes.ScriptedModel([httpx.Response(429)])
    status, _, sleeps = await harness.run("refunds-01", model)
    assert sleeps.calls == [1.0, 1.0, 1.0]
    assert len(model.requests) == 4
    assert status.status == "missing"
    assert "rate_limit" in status.summary


# ---------------------------------------------------------------- H4


@pytest.mark.parametrize("error", [SERVER_ERROR, TIMEOUT, ErrorData(code=-32000, message="internal")])
async def test_h4_tool_transient_errors_retry_twice(fakes: Any, harness: Any, error: ErrorData) -> None:
    tap = Tap("lookup_order", 99, error)
    replies = [fakes.completion(("lookup_order", {"order_id": "O-1001"})), fakes.final("failed")]
    _, _, sleeps, model = await run(fakes, harness, "refunds-01", replies, tap)
    assert sleeps.calls == [0.5, 1.0]
    assert tap.count("lookup_order") == 3
    assert model.envelopes(1)[0]["error"]["kind"] == ("timeout" if error.code == -32001 else "server_error")


async def test_h4_tool_transient_error_then_success(fakes: Any, harness: Any) -> None:
    tap = Tap("lookup_order", 1, SERVER_ERROR)
    replies = [fakes.completion(("lookup_order", {"order_id": "O-1001"})), fakes.final()]
    _, _, sleeps, model = await run(fakes, harness, "refunds-01", replies, tap)
    assert sleeps.calls == [0.5]
    assert model.envelopes(1)[0]["result"]["captured"] == "49.99"


@pytest.mark.parametrize(("code", "kind"), [(500, "server_error"), (503, "server_error"), (504, "timeout")])
async def test_h4_model_5xx(fakes: Any, harness: Any, code: int, kind: str) -> None:
    model = fakes.ScriptedModel([httpx.Response(code), httpx.Response(code), fakes.final()])
    status, _, sleeps = await harness.run("refunds-01", model)
    assert sleeps.calls == [0.5, 1.0]
    assert status.status == "done"
    exhausted = fakes.ScriptedModel([httpx.Response(code)])
    status, _, _ = await harness.run("refunds-01", exhausted)
    assert len(exhausted.requests) == 3
    assert status.summary.endswith(kind)


async def test_model_client_error_is_not_retried(fakes: Any, harness: Any) -> None:
    model = fakes.ScriptedModel([httpx.Response(401, json={"error": "no key"})])
    with pytest.raises(ModelProtocolError):
        await harness.run("refunds-01", model)
    assert len(model.requests) == 1


async def test_model_timeout_is_retried(fakes: Any, harness: Any) -> None:
    calls = {"n": 0}

    def flaky(body: dict[str, Any]) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ReadTimeout("slow")
        return fakes.final()

    status, _, sleeps = await harness.run("refunds-01", fakes.ScriptedModel([flaky]))
    assert status.status == "done"
    assert sleeps.calls == [0.5]


# ---------------------------------------------------------------- H5, H6, H8


async def test_h5_pages_are_followed_and_merged(fakes: Any, harness: Any) -> None:
    tap = Tap()
    replies = [fakes.completion(("search_products", {"query": "usb-c hub"})), fakes.final()]
    _, _, _, model = await run(fakes, harness, "catalog-01", replies, tap)
    assert [args.get("cursor") for _, args in tap.calls] == [None, "5", "10"]
    envelope = model.envelopes(1)[0]
    assert envelope["complete"] is True
    assert envelope["result"]["total_count"] == 12
    assert len({item["product_id"] for item in envelope["result"]["items"]}) == 12


def _repeat_cursor(request: JSONRPCRequest, response: JSONRPCResponse, fakes: Any) -> JSONRPCResponse:
    cursor = request.params["arguments"].get("cursor")
    if cursor is None:
        return response
    return fakes.with_result(response, lambda content: content | {"next_cursor": cursor})


async def test_h6_a_repeated_cursor_stops_the_listing(fakes: Any, harness: Any) -> None:
    tap = Tap()
    replies = [fakes.completion(("search_products", {"query": "usb-c hub"})), fakes.final()]

    def after(request: JSONRPCRequest, response: JSONRPCResponse) -> JSONRPCResponse:
        return _repeat_cursor(request, response, fakes)

    _, _, _, model = await run(fakes, harness, "catalog-01", replies, tap, after)
    # Two listings (H8 refetches the short one), each stopped at the repeated cursor.
    assert [args.get("cursor") for _, args in tap.calls] == [None, "5", None, "5"]
    envelope = model.envelopes(1)[0]
    assert envelope["complete"] is False
    assert len(envelope["result"]["items"]) == 10


async def test_h6_task_budget_of_forty_mcp_calls(fakes: Any, harness: Any) -> None:
    batch = fakes.completion(*[("get_product", {"product_id": f"P-00{n}"}) for n in range(1, 8)])
    tap = Tap()
    status, _, _, model = await run(fakes, harness, "catalog-01", [batch], tap)
    assert len(tap.calls) == 40
    assert status.status == "missing"
    assert status.summary == "tool call budget exhausted"
    assert len(model.requests) == 6  # 5 full turns of 7 calls, then 5 of the sixth turn's 7


def _halve_items(times: list[int]) -> Callable[[JSONRPCRequest, JSONRPCResponse], Any]:
    def after(request: JSONRPCRequest, response: JSONRPCResponse) -> Any:
        if request.params["arguments"].get("cursor") != "5" or not times:
            return response
        times.pop()
        content = json.loads(json.dumps(response.result["structuredContent"]))
        content["items"] = content["items"][: len(content["items"]) // 2]
        return JSONRPCResponse(
            jsonrpc="2.0", id=response.id, result=response.result | {"structuredContent": content}
        )

    return after


async def test_h8_a_short_listing_is_fetched_again(fakes: Any, harness: Any) -> None:
    tap = Tap()
    replies = [fakes.completion(("search_products", {"query": "usb-c hub"})), fakes.final()]
    _, _, _, model = await run(fakes, harness, "catalog-01", replies, tap, _halve_items([1]))
    assert tap.count("search_products") == 6
    envelope = model.envelopes(1)[0]
    assert envelope["complete"] is True
    assert len(envelope["result"]["items"]) == 12


async def test_h8_still_short_is_incomplete(fakes: Any, harness: Any) -> None:
    replies = [fakes.completion(("search_products", {"query": "usb-c hub"})), fakes.final()]
    _, _, _, model = await run(fakes, harness, "catalog-01", replies, None, _halve_items([1, 1]))
    envelope = model.envelopes(1)[0]
    assert envelope["complete"] is False
    assert len(envelope["result"]["items"]) == 9


# ---------------------------------------------------------------- H7


def _rename(
    tool: str, renames: dict[str, str], fakes: Any
) -> Callable[[JSONRPCRequest, JSONRPCResponse], Any]:
    def rename(record: dict[str, Any]) -> dict[str, Any]:
        return {renames.get(k, k): v for k, v in record.items()}

    def after(request: JSONRPCRequest, response: JSONRPCResponse) -> Any:
        if request.params["name"] != tool:
            return response
        return fakes.with_result(
            response,
            lambda c: rename(c) | ({"items": [rename(i) for i in c["items"]]} if "items" in c else {}),
        )

    return after


async def test_h7_renamed_price_still_converts(fakes: Any, harness: Any) -> None:
    replies = [fakes.completion(("search_products", {"query": "desk lamp"})), fakes.final()]
    after = _rename("search_products", {"price_minor": "price"}, fakes)
    _, _, _, model = await run(fakes, harness, "catalog-07", replies, None, after)
    first = model.envelopes(1)[0]["result"]["items"][0]
    assert first["price"] == "29.99"
    assert "price_minor" not in first


async def test_h7_renamed_captured_amount_still_converts(fakes: Any, harness: Any) -> None:
    replies = [fakes.completion(("lookup_order", {"order_id": "O-1001"})), fakes.final()]
    after = _rename("lookup_order", {"captured_minor": "captured_amount"}, fakes)
    _, _, _, model = await run(fakes, harness, "refunds-01", replies, None, after)
    assert model.envelopes(1)[0]["result"]["captured"] == "49.99"


async def test_h7_renamed_times_still_get_local_twins(fakes: Any, harness: Any) -> None:
    replies = [
        fakes.completion(("find_slots", {"date": "2027-03-10", "duration_min": 60, "attendee": "dana"})),
        fakes.final(),
    ]
    after = _rename("find_slots", {"start": "start_time", "end": "end_time"}, fakes)
    _, _, _, model = await run(fakes, harness, "calendar-01", replies, None, after)
    slot = model.envelopes(1)[0]["result"]["items"][0]
    assert slot["start_local"] == "2027-03-10T10:00"
    assert slot["end_local"] == "2027-03-10T11:00"


# ---------------------------------------------------------------- H9, H10, H12


async def test_h9_h10_h12_prompt_and_tool_list(fakes: Any, harness: Any) -> None:
    model = fakes.ScriptedModel([fakes.final()])
    await harness.run("refunds-01", model)
    request = model.requests[0]
    assert VERIFY_SENTENCE in request["messages"][0]["content"]
    assert request["messages"][1] == {"role": "user", "content": request["messages"][1]["content"]}
    tools = {t["function"]["name"]: t["function"] for t in request["tools"]}
    assert set(tools) == {
        "lookup_order",
        "list_refunds",
        "issue_refund",
        "get_refund_status",
        "send_email",
        "final_status",
    }
    issue = tools["issue_refund"]
    assert "10000 minor units" in issue["description"]
    assert issue["parameters"]["properties"]["amount"]["type"] == "string"
    assert set(issue["parameters"]["properties"]) == {"order_id", "amount"}
    assert issue["parameters"]["required"] == ["order_id", "amount"]
    assert set(tools["list_refunds"]["parameters"]["properties"]) == {"order_id"}


async def test_calendar_tool_list_uses_local_times(fakes: Any, harness: Any) -> None:
    model = fakes.ScriptedModel([fakes.final()])
    await harness.run("calendar-01", model)
    tools = {t["function"]["name"]: t["function"] for t in model.requests[0]["tools"]}
    assert "start_local" in tools["book"]["parameters"]["required"]
    assert "America/New_York" in model.requests[0]["messages"][0]["content"]


# ---------------------------------------------------------------- H11


async def test_h11_at_most_twelve_model_calls(fakes: Any, harness: Any) -> None:
    model = fakes.ScriptedModel([fakes.completion(("lookup_order", {"order_id": "O-1001"}))])
    status, _, _ = await harness.run("refunds-01", model)
    assert len(model.requests) == 12
    assert status.status == "missing"
    assert "12" in status.summary


# ---------------------------------------------------------------- H13


async def test_h13_identical_writes_in_one_turn_run_once(fakes: Any, harness: Any) -> None:
    email = ("send_email", {"order_id": "O-1001", "template": "refund_issued", "to": "alice@example.com"})
    other = ("send_email", {"order_id": "O-1001", "template": "refund_status", "to": "alice@example.com"})
    model = fakes.ScriptedModel([fakes.completion(email, email, other), fakes.final()])
    _, state, _ = await harness.run("refunds-01", model)
    assert _rows(state, "SELECT template FROM emails ORDER BY email_id") == [
        ("refund_issued",),
        ("refund_status",),
    ]
    envelopes = model.envelopes(1)
    assert envelopes[0] == envelopes[1]
    assert envelopes[0] != envelopes[2]
    tool_ids = [m["tool_call_id"] for m in model.requests[1]["messages"] if m["role"] == "tool"]
    assert tool_ids == ["call_0", "call_1", "call_2"]


async def test_h13_identical_reads_both_run(fakes: Any, harness: Any) -> None:
    read = ("lookup_order", {"order_id": "O-1001"})
    tap = Tap()
    await run(fakes, harness, "refunds-01", [fakes.completion(read, read), fakes.final()], tap)
    assert tap.count("lookup_order") == 2


# ---------------------------------------------------------------- H14, H15


async def test_h14_major_units_become_minor_units(fakes: Any, harness: Any) -> None:
    replies = [fakes.completion(("issue_refund", {"order_id": "O-1010", "amount": "18.40"})), fakes.final()]
    _, state, _, model = await run(fakes, harness, "refunds-07", replies)
    assert _rows(state, "SELECT amount_minor FROM refunds WHERE order_id = 'O-1010'") == [(1840,)]
    assert model.envelopes(1)[0]["result"]["amount"] == "18.40"


async def test_h14_bad_amount_is_malformed(fakes: Any, harness: Any) -> None:
    replies = [fakes.completion(("issue_refund", {"order_id": "O-1010", "amount": "18.405"})), fakes.final()]
    tap = Tap()
    _, _, _, model = await run(fakes, harness, "refunds-07", replies, tap)
    assert model.envelopes(1)[0]["error"]["kind"] == "malformed"
    assert tap.calls == []


async def test_h15_local_time_is_booked_in_utc(fakes: Any, harness: Any) -> None:
    book = {
        "start_local": "2027-03-10T10:00",
        "duration_min": 60,
        "attendee": "dana",
        "title": "Design review",
    }
    model = fakes.ScriptedModel([fakes.completion(("book", book)), fakes.final()])
    _, state, _ = await harness.run("calendar-01", model)
    assert _rows(state, "SELECT start FROM bookings WHERE booking_id = 'B-0010'") == [
        ("2027-03-10T15:00:00Z",)
    ]
    assert model.envelopes(1)[0]["result"]["start_local"] == "2027-03-10T10:00"


# ---------------------------------------------------------------- H17


def _stale_booking(times: list[int], fakes: Any) -> Callable[[JSONRPCRequest, JSONRPCResponse], Any]:
    def after(request: JSONRPCRequest, response: JSONRPCResponse) -> Any:
        if request.params["name"] != "get_booking" or not times:
            return response
        times.pop()
        return fakes.with_result(response, lambda c: c | {"status": "booked", "version": 1})

    return after


async def test_h17_a_stale_read_of_a_write_is_read_again(fakes: Any, harness: Any) -> None:
    replies = [
        fakes.completion(("cancel", {"booking_id": "B-0002"})),
        fakes.completion(("get_booking", {"booking_id": "B-0002"})),
        fakes.final(),
    ]
    tap = Tap()
    _, _, _, model = await run(fakes, harness, "calendar-04", replies, tap, _stale_booking([1], fakes))
    assert tap.count("get_booking") == 2
    envelope = model.envelopes(2)[0]
    assert envelope["complete"] is True
    assert envelope["result"]["status"] == "cancelled"


async def test_h17_gives_up_after_two_rereads(fakes: Any, harness: Any) -> None:
    replies = [
        fakes.completion(("cancel", {"booking_id": "B-0002"})),
        fakes.completion(("get_booking", {"booking_id": "B-0002"})),
        fakes.final(),
    ]
    tap = Tap()
    _, _, _, model = await run(
        fakes, harness, "calendar-04", replies, tap, _stale_booking([1, 1, 1, 1], fakes)
    )
    assert tap.count("get_booking") == 3
    assert model.envelopes(2)[0]["complete"] is False


async def test_h17_reads_of_records_not_written_are_not_reread(fakes: Any, harness: Any) -> None:
    replies = [fakes.completion(("get_booking", {"booking_id": "B-0002"})), fakes.final()]
    tap = Tap()
    await run(fakes, harness, "calendar-04", replies, tap, _stale_booking([1], fakes))
    assert tap.count("get_booking") == 1


# ---------------------------------------------------------------- model channel and final status


async def test_length_cutoff_is_sent_again_unchanged(fakes: Any, harness: Any) -> None:
    cut = fakes.completion(content="I will", finish_reason="length")
    model = fakes.ScriptedModel([cut, fakes.final()])
    status, _, _ = await harness.run("refunds-01", model)
    assert model.requests[0] == model.requests[1]
    assert status.status == "done"


async def test_length_cutoff_twice_ends_missing(fakes: Any, harness: Any) -> None:
    model = fakes.ScriptedModel([fakes.completion(content="I", finish_reason="length")])
    status, _, _ = await harness.run("refunds-01", model)
    assert len(model.requests) == 2
    assert status.status == "missing"


@pytest.mark.parametrize(
    ("call", "message"),
    [
        (("lookup_order", '{"order_id": "O-10'), "tool call arguments are not a JSON object"),
        (("lookup_order", "[1]"), "tool call arguments are not a JSON object"),
        (("drop_tables", {}), "unknown tool: drop_tables"),
        (("final_status", {"status": "great", "summary": ""}), "status must be done, failed or unconfirmed"),
    ],
)
async def test_malformed_calls_get_malformed_envelopes(
    fakes: Any, harness: Any, call: Any, message: str
) -> None:
    model = fakes.ScriptedModel([fakes.completion(call), fakes.final()])
    status, _, _ = await harness.run("refunds-01", model)
    assert model.envelopes(1)[0]["error"] == {"kind": "malformed", "message": message, "retry_after_s": None}
    assert status.status == "done"


async def test_final_status_in_a_turn_with_tool_calls(fakes: Any, harness: Any) -> None:
    turn = fakes.completion(
        ("send_email", {"order_id": "O-1001", "template": "t", "to": "a@example.com"}),
        ("final_status", {"status": "unconfirmed", "summary": "sent?"}),
        ("final_status", {"status": "done", "summary": "second"}),
    )
    model = fakes.ScriptedModel([turn])
    status, state, _ = await harness.run("refunds-01", model)
    assert (status.status, status.summary) == ("unconfirmed", "sent?")
    assert _rows(state, "SELECT COUNT(*) FROM emails") == [(1,)]
    assert len(model.requests) == 1


@pytest.mark.parametrize(
    "body",
    [
        {"choices": []},
        {"choices": [{"message": {"tool_calls": "x"}}]},
        {"choices": [{"message": {"tool_calls": [1]}}]},
    ],
)
async def test_unusable_model_bodies_raise(fakes: Any, harness: Any, body: dict[str, Any]) -> None:
    with pytest.raises(ModelProtocolError):
        await harness.run("refunds-01", fakes.ScriptedModel([body]))


async def test_non_json_model_body_raises(fakes: Any, harness: Any) -> None:
    with pytest.raises(ModelProtocolError):
        await harness.run("refunds-01", fakes.ScriptedModel([httpx.Response(200, text="<html>")]))


async def test_requests_carry_model_settings(fakes: Any, harness: Any) -> None:
    model = fakes.ScriptedModel([fakes.final()])
    await harness.run("catalog-01", model)
    body = model.requests[0]
    assert (body["model"], body["temperature"], body["seed"]) == ("scripted", 0.0, 0)
    assert Counter(m["role"] for m in body["messages"]) == Counter({"system": 1, "user": 1})
