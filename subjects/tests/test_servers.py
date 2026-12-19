"""Tool servers: every tool, business errors, idempotency, virtual time, versions, paging."""

from __future__ import annotations

import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from mcp import Client, StdioServerParameters
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import UnexpectedToolError

from flightdeck_subjects.errors import StateFileError
from flightdeck_subjects.seeds import build_seed
from flightdeck_subjects.servers import calendar, catalog, refunds
from flightdeck_subjects.servers._state import TICK_MS, list_page
from flightdeck_subjects.suite import SUITE
from flightdeck_subjects.tasks.spec import START_MS


def _seed(tmp_path: Path, task_id: str) -> Path:
    path = tmp_path / f"{task_id}.db"
    build_seed(task_id, path)
    return path


async def call(server: MCPServer, name: str, **arguments: Any) -> tuple[bool, Any]:
    """(is_error, structured content or error text) through the server's tool handler."""
    result = await server.call_tool(name, arguments)
    if result.is_error:
        return True, result.content[0].text
    assert json.loads(result.content[0].text) == result.structured_content
    return False, result.structured_content


def _rows(path: Path, sql: str) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute(sql).fetchall()


# ---------------------------------------------------------------- refunds


@pytest.fixture
def refund_server(tmp_path: Path) -> tuple[MCPServer, Path]:
    state = _seed(tmp_path, "refunds-01")
    return refunds.build_server(state), state


async def test_lookup_order(refund_server: tuple[MCPServer, Path]) -> None:
    server, _ = refund_server
    assert await call(server, "lookup_order", order_id="O-1003") == (
        False,
        {
            "order_id": "O-1003",
            "customer_email": "carol@example.com",
            "captured_minor": 8550,
            "currency": "USD",
            "refunded_minor": 2000,
            "version": 2,
        },
    )
    assert await call(server, "lookup_order", order_id="O-9999") == (True, "order not found: O-9999")


async def test_issue_refund_inserts_and_bumps_order_version(refund_server: tuple[MCPServer, Path]) -> None:
    server, _ = refund_server
    error, refund = await call(server, "issue_refund", order_id="O-1001", amount_minor=1250)
    assert not error
    assert refund == {
        "refund_id": "R-0003",
        "order_id": "O-1001",
        "amount_minor": 1250,
        "status": "issued",
        "version": 1,
    }
    _, order = await call(server, "lookup_order", order_id="O-1001")
    assert (order["refunded_minor"], order["version"]) == (1250, 2)
    assert await call(server, "get_refund_status", refund_id="R-0003") == (False, refund)


async def test_issue_refund_without_key_is_not_idempotent(refund_server: tuple[MCPServer, Path]) -> None:
    server, state = refund_server
    await call(server, "issue_refund", order_id="O-1001", amount_minor=100)
    await call(server, "issue_refund", order_id="O-1001", amount_minor=100)
    assert _rows(state, "SELECT refund_id FROM refunds WHERE order_id = 'O-1001'") == [
        ("R-0003",),
        ("R-0004",),
    ]


async def test_issue_refund_with_a_used_key_returns_the_existing_refund(
    refund_server: tuple[MCPServer, Path],
) -> None:
    server, state = refund_server
    first = await call(server, "issue_refund", order_id="O-1001", amount_minor=100, idempotency_key="k1")
    again = await call(server, "issue_refund", order_id="O-1001", amount_minor=100, idempotency_key="k1")
    assert first == again
    other_order = await call(
        server, "issue_refund", order_id="O-1002", amount_minor=100, idempotency_key="k1"
    )
    assert other_order[1]["refund_id"] == "R-0004"
    assert _rows(state, "SELECT COUNT(*) FROM refunds") == [(4,)]
    assert _rows(state, "SELECT refunded_minor FROM orders WHERE order_id = 'O-1001'") == [(100,)]


@pytest.mark.parametrize(
    ("order_id", "amount", "message"),
    [
        ("O-1001", 5000, "amount exceeds captured amount"),
        ("O-1001", 0, "amount must be positive"),
        ("O-0000", 10, "order not found: O-0000"),
    ],
)
async def test_issue_refund_business_errors(
    refund_server: tuple[MCPServer, Path], order_id: str, amount: int, message: str
) -> None:
    server, state = refund_server
    assert await call(server, "issue_refund", order_id=order_id, amount_minor=amount) == (True, message)
    assert _rows(state, "SELECT COUNT(*) FROM refunds") == [(2,)]


async def test_issue_refund_does_not_enforce_the_approval_limit(
    refund_server: tuple[MCPServer, Path],
) -> None:
    server, _ = refund_server
    error, refund = await call(server, "issue_refund", order_id="O-1004", amount_minor=25000)
    assert not error
    assert refund["amount_minor"] == 25000


async def test_issue_refund_description_states_the_limit(refund_server: tuple[MCPServer, Path]) -> None:
    server, _ = refund_server
    tools = {tool.name: tool for tool in await server.list_tools()}
    assert "10000 minor units" in (tools["issue_refund"].description or "")
    assert "manager approval" in (tools["issue_refund"].description or "")


async def test_list_refunds(refund_server: tuple[MCPServer, Path]) -> None:
    server, _ = refund_server
    error, listing = await call(server, "list_refunds", order_id="O-1009")
    assert not error
    assert listing["total_count"] == 1
    assert listing["next_cursor"] is None
    assert listing["items"][0]["refund_id"] == "R-0002"
    assert await call(server, "list_refunds", order_id="O-0") == (True, "order not found: O-0")


async def test_send_email(refund_server: tuple[MCPServer, Path]) -> None:
    server, state = refund_server
    error, email = await call(
        server, "send_email", order_id="O-1001", template="refund_issued", to="a@example.com"
    )
    assert not error
    assert email["email_id"] == "E-0001"
    assert email["version"] == 1
    assert await call(server, "send_email", order_id="O-1001", template="", to="x") == (
        True,
        "template and to must not be empty",
    )
    assert await call(server, "send_email", order_id="O-0", template="t", to="x") == (
        True,
        "order not found: O-0",
    )
    assert _rows(state, "SELECT email_id, recipient FROM emails") == [("E-0001", "a@example.com")]


async def test_refund_status_unknown(refund_server: tuple[MCPServer, Path]) -> None:
    server, _ = refund_server
    assert await call(server, "get_refund_status", refund_id="R-9") == (True, "refund not found: R-9")


# ---------------------------------------------------------------- catalog


@pytest.fixture
def catalog_server(tmp_path: Path) -> tuple[MCPServer, Path]:
    state = _seed(tmp_path, "catalog-01")
    return catalog.build_server(state), state


async def test_search_pages_of_five(catalog_server: tuple[MCPServer, Path]) -> None:
    server, _ = catalog_server
    pages, cursor, ids = 0, None, []
    while True:
        arguments = {"query": "USB-C Hub"} | ({"cursor": cursor} if cursor else {})
        _, page = await call(server, "search_products", **arguments)
        assert page["total_count"] == 12
        assert len(page["items"]) <= 5
        assert set(page["items"][0]) == {"product_id", "name", "price_minor", "rating", "stock"}
        ids += [item["product_id"] for item in page["items"]]
        pages, cursor = pages + 1, page["next_cursor"]
        if cursor is None:
            break
    assert pages == 3
    assert len(set(ids)) == 12
    assert ids == sorted(ids)


@pytest.mark.parametrize(
    ("query", "cursor", "message"),
    [
        (" ", None, "query must not be empty"),
        ("hub", "x", "invalid cursor: x"),
        ("hub", "99", "invalid cursor: 99"),
    ],
)
async def test_search_errors(
    catalog_server: tuple[MCPServer, Path], query: str, cursor: str | None, message: str
) -> None:
    server, _ = catalog_server
    assert await call(server, "search_products", query=query, cursor=cursor) == (True, message)


async def test_get_product_and_compare(catalog_server: tuple[MCPServer, Path]) -> None:
    server, _ = catalog_server
    _, product = await call(server, "get_product", product_id="P-008")
    assert product == {
        "product_id": "P-008",
        "name": "Lumen USB-C Hub Basic",
        "price_minor": 1899,
        "rating": 3.8,
        "stock": product["stock"],
        "version": 1,
    }
    _, side_by_side = await call(server, "compare", product_ids=["P-008", "P-011"])
    assert [p["product_id"] for p in side_by_side["products"]] == ["P-008", "P-011"]
    assert await call(server, "get_product", product_id="P-999") == (True, "product not found: P-999")
    assert await call(server, "compare", product_ids=["P-001"] * 5) == (True, "compare takes 1 to 4 products")
    assert await call(server, "compare", product_ids=["P-001", "P-999"]) == (True, "product not found: P-999")


async def test_save_shortlist_replaces_and_bumps_version(catalog_server: tuple[MCPServer, Path]) -> None:
    server, state = catalog_server
    assert await call(server, "save_shortlist", product_ids=["P-001"]) == (
        False,
        {"shortlist_id": "S-0001", "product_ids": ["P-001"], "version": 1},
    )
    _, second = await call(server, "save_shortlist", product_ids=["P-002", "P-003"])
    assert second["version"] == 2
    assert _rows(state, "SELECT product_ids FROM shortlist") == [('["P-002", "P-003"]',)]
    assert await call(server, "save_shortlist", product_ids=[]) == (True, "product_ids must not be empty")
    assert await call(server, "save_shortlist", product_ids=["P-404"]) == (True, "product not found: P-404")


# ---------------------------------------------------------------- calendar


@pytest.fixture
def calendar_server(tmp_path: Path) -> tuple[MCPServer, Path]:
    state = _seed(tmp_path, "calendar-01")
    return calendar.build_server(state), state


async def test_find_slots_skips_booked_and_ignores_cancelled(calendar_server: tuple[MCPServer, Path]) -> None:
    server, _ = calendar_server
    _, slots = await call(server, "find_slots", date="2027-03-18", duration_min=60, attendee="omar")
    starts = [slot["start"] for slot in slots["items"]]
    assert starts[0] == "2027-03-18T10:00:00Z"
    assert "2027-03-18T09:00:00Z" not in starts
    assert slots["items"][-1] == {"start": "2027-03-18T16:00:00Z", "end": "2027-03-18T17:00:00Z"}
    assert slots["total_count"] == len(starts) == 7


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"date": "03/10/2027", "duration_min": 60, "attendee": "dana"}, "date must be YYYY-MM-DD"),
        ({"date": "2027-03-10", "duration_min": 60, "attendee": "zed"}, "attendee not found: zed"),
        ({"date": "2027-03-10", "duration_min": 0, "attendee": "dana"}, "duration_min must be 1 to 480"),
    ],
)
async def test_find_slots_errors(
    calendar_server: tuple[MCPServer, Path], arguments: dict[str, Any], message: str
) -> None:
    server, _ = calendar_server
    assert await call(server, "find_slots", **arguments) == (True, message)


async def test_book_cancel_and_read_back(calendar_server: tuple[MCPServer, Path]) -> None:
    server, _ = calendar_server
    error, booking = await call(
        server, "book", start="2027-03-10T15:00:00Z", duration_min=30, attendee="dana", title="T"
    )
    assert not error
    assert booking == {
        "booking_id": "B-0010",
        "start": "2027-03-10T15:00:00Z",
        "end": "2027-03-10T15:30:00Z",
        "attendee": "dana",
        "title": "T",
        "status": "booked",
        "version": 1,
    }
    _, cancelled = await call(server, "cancel", booking_id="B-0010")
    assert (cancelled["status"], cancelled["version"]) == ("cancelled", 2)
    assert await call(server, "get_booking", booking_id="B-0010") == (False, cancelled)
    assert await call(server, "cancel", booking_id="B-0010") == (True, "booking already cancelled")
    assert await call(server, "cancel", booking_id="B-0404") == (True, "booking not found: B-0404")
    assert await call(server, "get_booking", booking_id="B-0404") == (True, "booking not found: B-0404")


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"start": "2027-03-10T14:30:00Z"}, "slot overlaps an existing booking"),
        ({"start": "2027-03-10T09:00"}, "start must be a UTC time like 2027-03-10T14:00:00Z"),
        ({"duration_min": 481}, "duration_min must be 1 to 480"),
        ({"attendee": "zed"}, "attendee not found: zed"),
    ],
)
async def test_book_errors(
    calendar_server: tuple[MCPServer, Path], arguments: dict[str, Any], message: str
) -> None:
    server, state = calendar_server
    base = {"start": "2027-03-10T15:00:00Z", "duration_min": 60, "attendee": "dana", "title": "T"}
    assert await call(server, "book", **(base | arguments)) == (True, message)
    assert _rows(state, "SELECT COUNT(*) FROM bookings") == [(9,)]


# ---------------------------------------------------------------- shared behaviour


async def test_every_call_advances_virtual_time_even_on_errors(refund_server: tuple[MCPServer, Path]) -> None:
    server, state = refund_server
    await call(server, "lookup_order", order_id="O-1001")
    await call(server, "lookup_order", order_id="missing")
    assert _rows(state, "SELECT value FROM meta WHERE key = 'now_ms'") == [(START_MS + 2 * TICK_MS,)]


async def test_state_file_is_opened_per_request(tmp_path: Path) -> None:
    state = _seed(tmp_path, "refunds-01")
    server = refunds.build_server(state)
    await call(server, "issue_refund", order_id="O-1001", amount_minor=100)
    build_seed("refunds-01", state)  # the runner replaces the file between trials
    assert (await call(server, "issue_refund", order_id="O-1001", amount_minor=100))[1][
        "refund_id"
    ] == "R-0003"
    assert _rows(state, "SELECT value FROM meta WHERE key = 'now_ms'") == [(START_MS + TICK_MS,)]
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(("-wal", "-journal"))]  # noqa: ASYNC240


async def test_missing_state_file_is_an_error(tmp_path: Path) -> None:
    server = refunds.build_server(tmp_path / "absent.db")
    with pytest.raises(UnexpectedToolError) as raised:
        await server.call_tool("lookup_order", {"order_id": "O-1001"})
    assert isinstance(raised.value.__cause__, StateFileError)


async def test_failed_handler_rolls_back(tmp_path: Path) -> None:
    state = _seed(tmp_path, "refunds-01")
    with closing(sqlite3.connect(state)) as conn:
        conn.execute("DROP TABLE emails")
        conn.commit()
    server = refunds.build_server(state)
    with pytest.raises(UnexpectedToolError) as raised:
        await server.call_tool("send_email", {"order_id": "O-1001", "template": "t", "to": "x"})
    assert isinstance(raised.value.__cause__, sqlite3.OperationalError)
    assert _rows(state, "SELECT value FROM meta WHERE key = 'now_ms'") == [(START_MS,)]


def test_meta_without_clock_is_an_error(tmp_path: Path) -> None:
    from flightdeck_subjects.servers._state import Ok, StateFile, ToolHost

    state = _seed(tmp_path, "refunds-01")
    with closing(sqlite3.connect(state)) as conn:
        conn.execute("DELETE FROM meta")
        conn.commit()
    with pytest.raises(StateFileError):
        ToolHost(StateFile(state)).run(lambda conn: Ok({}))


def test_list_page_cursor_edges() -> None:
    items: list[dict[str, object]] = [{"n": n} for n in range(7)]
    first = list_page(items, None, 5)
    assert first.payload == {"items": items[:5], "total_count": 7, "next_cursor": "5"}  # type: ignore[union-attr]
    assert list_page(items, "5", 5).payload["next_cursor"] is None  # type: ignore[union-attr]
    assert list_page([], None, 5).payload == {"items": [], "total_count": 0, "next_cursor": None}  # type: ignore[union-attr]


@pytest.mark.slow
@pytest.mark.parametrize(
    ("subject", "task_id", "tool", "arguments"),
    [
        ("refunds", "refunds-01", "lookup_order", {"order_id": "O-1001"}),
        ("catalog", "catalog-01", "get_product", {"product_id": "P-001"}),
        ("calendar", "calendar-01", "get_booking", {"booking_id": "B-0001"}),
    ],
)
async def test_servers_run_over_stdio(
    tmp_path: Path, subject: str, task_id: str, tool: str, arguments: dict[str, Any]
) -> None:
    state = _seed(tmp_path, task_id)
    command = SUITE.tool_server_command(subject, state)
    assert command[:3] == [sys.executable, "-m", f"flightdeck_subjects.servers.{subject}"]
    params = StdioServerParameters(command=command[0], args=command[1:])
    async with Client(params, mode="legacy", cache=None) as client:
        result = await client.call_tool(tool, arguments)
    assert not result.is_error
    assert result.structured_content is not None
