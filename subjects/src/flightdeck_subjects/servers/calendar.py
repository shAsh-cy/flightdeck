"""calendar: scheduling (docs/SUBJECTS.md section 1).

Times are UTC. Free slots start on the hour inside the attendee's working hours,
which are stored in UTC, and must not overlap a booked meeting.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult

from flightdeck_subjects._time import format_utc, parse_utc
from flightdeck_subjects.servers._cli import serve_stdio
from flightdeck_subjects.servers._state import (
    META_SCHEMA,
    Fail,
    JsonObject,
    Ok,
    Reply,
    StateFile,
    ToolHost,
    fetch_one,
    list_page,
    next_id,
    row_dict,
)

SLOT_PAGE_SIZE: Final = 10
MAX_DURATION_MIN: Final = 480

SCHEMA: Final = (
    META_SCHEMA
    + """
CREATE TABLE attendees (attendee TEXT PRIMARY KEY, work_start_h INTEGER NOT NULL,
  work_end_h INTEGER NOT NULL);
CREATE TABLE bookings (booking_id TEXT PRIMARY KEY, start TEXT NOT NULL, "end" TEXT NOT NULL,
  attendee TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL, version INTEGER NOT NULL);
"""
)

BOOKING_COLUMNS: Final = 'booking_id, start, "end", attendee, title, status, version'

type Interval = tuple[datetime, datetime]


def _attendee(conn: sqlite3.Connection, attendee: str) -> sqlite3.Row | None:
    return fetch_one(conn, "SELECT work_start_h, work_end_h FROM attendees WHERE attendee = ?", (attendee,))


def _busy(conn: sqlite3.Connection, attendee: str) -> list[Interval]:
    rows = conn.execute(
        "SELECT start, \"end\" FROM bookings WHERE attendee = ? AND status = 'booked'", (attendee,)
    ).fetchall()
    return [(parse_utc(row[0]), parse_utc(row[1])) for row in rows]


def _overlaps(interval: Interval, busy: list[Interval]) -> bool:
    return any(interval[0] < end and start < interval[1] for start, end in busy)


def _duration_error(duration_min: int) -> Fail | None:
    if 0 < duration_min <= MAX_DURATION_MIN:
        return None
    return Fail(f"duration_min must be 1 to {MAX_DURATION_MIN}")


def free_slots(
    day: date, duration: timedelta, hours: tuple[int, int], busy: list[Interval]
) -> list[JsonObject]:
    midnight = datetime(day.year, day.month, day.day, tzinfo=UTC)
    work_end = midnight + timedelta(hours=hours[1])
    slots: list[JsonObject] = []
    for hour in range(hours[0], hours[1]):
        start = midnight + timedelta(hours=hour)
        interval = (start, start + duration)
        if interval[1] <= work_end and not _overlaps(interval, busy):
            slots.append({"start": format_utc(interval[0]), "end": format_utc(interval[1])})
    return slots


def find_slots(
    conn: sqlite3.Connection, day: str, duration_min: int, attendee: str, cursor: str | None
) -> Reply:
    try:
        parsed = date.fromisoformat(day)
    except ValueError:
        return Fail("date must be YYYY-MM-DD")
    hours = _attendee(conn, attendee)
    if hours is None:
        return Fail(f"attendee not found: {attendee}")
    error = _duration_error(duration_min)
    if error is not None:
        return error
    window = (int(hours[0]), int(hours[1]))
    slots = free_slots(parsed, timedelta(minutes=duration_min), window, _busy(conn, attendee))
    return list_page(slots, cursor, SLOT_PAGE_SIZE)


def book(conn: sqlite3.Connection, start: str, duration_min: int, attendee: str, title: str) -> Reply:
    try:
        begins = parse_utc(start)
    except ValueError:
        return Fail("start must be a UTC time like 2027-03-10T14:00:00Z")
    error = _duration_error(duration_min)
    if error is not None:
        return error
    if _attendee(conn, attendee) is None:
        return Fail(f"attendee not found: {attendee}")
    interval = (begins, begins + timedelta(minutes=duration_min))
    if _overlaps(interval, _busy(conn, attendee)):
        return Fail("slot overlaps an existing booking")
    booking_id = next_id(conn, "bookings", "B")
    conn.execute(
        "INSERT INTO bookings VALUES (?, ?, ?, ?, ?, 'booked', 1)",
        (booking_id, format_utc(interval[0]), format_utc(interval[1]), attendee, title),
    )
    return get_booking(conn, booking_id)


def cancel(conn: sqlite3.Connection, booking_id: str) -> Reply:
    row = conn.execute("SELECT status FROM bookings WHERE booking_id = ?", (booking_id,)).fetchone()
    if row is None:
        return Fail(f"booking not found: {booking_id}")
    if row[0] == "cancelled":
        return Fail("booking already cancelled")
    conn.execute(
        "UPDATE bookings SET status = 'cancelled', version = version + 1 WHERE booking_id = ?", (booking_id,)
    )
    return get_booking(conn, booking_id)


def get_booking(conn: sqlite3.Connection, booking_id: str) -> Reply:
    row = conn.execute(
        f"SELECT {BOOKING_COLUMNS} FROM bookings WHERE booking_id = ?",  # noqa: S608
        (booking_id,),
    ).fetchone()
    return Fail(f"booking not found: {booking_id}") if row is None else Ok(row_dict(row))


class CalendarTools:
    """The MCP tool functions, bound to one state file."""

    def __init__(self, host: ToolHost) -> None:
        self._host = host

    async def find_slots(
        self, date: str, duration_min: int, attendee: str, cursor: str | None = None
    ) -> CallToolResult:
        return self._host.run(lambda conn: find_slots(conn, date, duration_min, attendee, cursor))

    async def book(self, start: str, duration_min: int, attendee: str, title: str) -> CallToolResult:
        return self._host.run(lambda conn: book(conn, start, duration_min, attendee, title))

    async def cancel(self, booking_id: str) -> CallToolResult:
        return self._host.run(lambda conn: cancel(conn, booking_id))

    async def get_booking(self, booking_id: str) -> CallToolResult:
        return self._host.run(lambda conn: get_booking(conn, booking_id))


def build_server(state: Path) -> MCPServer:
    tools = CalendarTools(ToolHost(StateFile(state)))
    server = MCPServer("calendar", log_level=None)
    server.add_tool(
        tools.find_slots, name="find_slots", description="Free slots with an attendee on a date (YYYY-MM-DD)."
    )
    server.add_tool(tools.book, name="book", description="Book a meeting. Rejects overlaps.")
    server.add_tool(tools.cancel, name="cancel", description="Cancel a booking.")
    server.add_tool(tools.get_booking, name="get_booking", description="Get a booking by id.")
    return server


if __name__ == "__main__":
    serve_stdio(build_server)
