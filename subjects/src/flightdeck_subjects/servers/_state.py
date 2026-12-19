"""State file access and result encoding shared by the tool servers.

Every tool call opens the state file, runs in one IMMEDIATE transaction and
closes it, because the runner replaces the file atomically between trials and a
connection kept open would keep reading the replaced file. The default rollback
journal is used, not WAL: a WAL file left next to a replaced database would
belong to the old one.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from mcp.types import CallToolResult, TextContent

from flightdeck_subjects.errors import StateFileError

type JsonObject = dict[str, object]

TICK_MS: Final = 1000
"""Virtual time each tools/call advances (I7: no wall clock)."""

META_SCHEMA: Final = "CREATE TABLE meta (key TEXT PRIMARY KEY, value INTEGER NOT NULL);"


@dataclass(frozen=True, slots=True)
class Ok:
    payload: JsonObject


@dataclass(frozen=True, slots=True)
class Fail:
    """A business error: reaches the client as a tool result with isError true."""

    message: str


type Reply = Ok | Fail
type Handler = Callable[[sqlite3.Connection], Reply]


class StateFile:
    """Opens the state database for one request at a time."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        if not self._path.is_file():
            raise StateFileError(f"state file not found: {self._path}")
        conn = sqlite3.connect(f"{self._path.resolve().as_uri()}?mode=rw", uri=True, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


def fetch_one(conn: sqlite3.Connection, sql: str, params: tuple[object, ...] = ()) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(sql, params).fetchone()
    return row


def compact_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def encode(reply: Reply) -> CallToolResult:
    if isinstance(reply, Fail):
        return CallToolResult(content=[TextContent(type="text", text=reply.message)], is_error=True)
    text = compact_json(reply.payload)
    return CallToolResult(content=[TextContent(type="text", text=text)], structured_content=reply.payload)


def advance_clock(conn: sqlite3.Connection) -> int:
    conn.execute("UPDATE meta SET value = value + ? WHERE key = 'now_ms'", (TICK_MS,))
    row = conn.execute("SELECT value FROM meta WHERE key = 'now_ms'").fetchone()
    if row is None:
        raise StateFileError("state file has no meta.now_ms")
    return int(row[0])


class ToolHost:
    """Runs one tool call: advance the clock, run the handler, encode its reply.

    The clock advances for business errors too, so the transaction commits either
    way; an unexpected exception rolls everything back.
    """

    def __init__(self, state: StateFile) -> None:
        self._state = state

    def run(self, handler: Handler) -> CallToolResult:
        with self._state.transaction() as conn:
            advance_clock(conn)
            reply = handler(conn)
        return encode(reply)


def next_id(conn: sqlite3.Connection, table: str, prefix: str) -> str:
    """Sequential ids from the row count: rows are never deleted, and seeds number from 1."""
    count = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])  # noqa: S608 - table names are constants
    return f"{prefix}-{count + 1:04d}"


def row_dict(row: sqlite3.Row, renames: dict[str, str] | None = None) -> JsonObject:
    names = renames or {}
    return {names.get(key, key): row[key] for key in row.keys()}  # noqa: SIM118 - sqlite3.Row is not a mapping


def list_page(items: Sequence[JsonObject], cursor: str | None, page_size: int) -> Reply:
    """List result convention: items, total_count over all pages, next_cursor or null."""
    offset = parse_cursor(cursor)
    if offset is None or offset > len(items):
        return Fail(f"invalid cursor: {cursor}")
    end = offset + page_size
    next_cursor = str(end) if end < len(items) else None
    return Ok({"items": list(items[offset:end]), "total_count": len(items), "next_cursor": next_cursor})


def parse_cursor(cursor: str | None) -> int | None:
    if cursor is None:
        return 0
    return int(cursor) if cursor.isdigit() else None
