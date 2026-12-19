"""List tools: the harness pages through results so the model sees one merged list.

H5 is ``follow_cursors`` (follow next_cursor, at most 20 pages). H6 is
``CursorGuard`` (a cursor already requested ends the listing as incomplete).
H8 is ``list_all`` (a listing shorter than total_count is fetched once more).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final

from flightdeck_subjects.agents.loop.outcomes import CallOutcome, Failure, JsonObject, Success

MAX_PAGES: Final = 20

type FetchPage = Callable[[str | None], Awaitable[CallOutcome]]


@dataclass(frozen=True, slots=True)
class Page:
    items: list[JsonObject]
    total_count: int
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class Listing:
    items: list[JsonObject]
    total_count: int
    complete: bool

    @property
    def short(self) -> bool:
        return len(self.items) < self.total_count

    def as_outcome(self) -> Success:
        return Success(
            {"items": self.items, "total_count": self.total_count}, self.complete and not self.short
        )


def parse_page(result: JsonObject) -> Page | Failure:
    items, total, cursor = result.get("items"), result.get("total_count"), result.get("next_cursor")
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        return Failure("malformed", "list result without an items list")
    if not isinstance(total, int) or not (cursor is None or isinstance(cursor, str)):
        return Failure("malformed", "list result without total_count or next_cursor")
    return Page(items, total, cursor)


class CursorGuard:
    """H6: remembers the cursors requested in one listing."""

    def __init__(self) -> None:
        self._requested: set[str | None] = set()

    def admit(self, cursor: str | None) -> bool:
        if cursor in self._requested:
            return False
        self._requested.add(cursor)
        return True


async def follow_cursors(fetch: FetchPage) -> Listing | Failure:
    """H5: follow next_cursor until it is null, merging items."""
    guard, items, total, cursor = CursorGuard(), list[JsonObject](), 0, None
    for _ in range(MAX_PAGES):
        if not guard.admit(cursor):
            return Listing(items, total, complete=False)
        outcome = await fetch(cursor)
        page = parse_page(outcome.result) if isinstance(outcome, Success) else outcome
        if isinstance(page, Failure):
            return page
        items += page.items
        total = max(total, page.total_count)
        cursor = page.next_cursor
        if cursor is None:
            return Listing(items, total, complete=True)
    return Listing(items, total, complete=False)


async def list_all(fetch: FetchPage) -> CallOutcome:
    """H8: refetch a short listing once; if it is still short it is reported incomplete."""
    first = await follow_cursors(fetch)
    if isinstance(first, Failure) or not first.short:
        return first if isinstance(first, Failure) else first.as_outcome()
    second = await follow_cursors(fetch)
    if isinstance(second, Failure) or len(second.items) < len(first.items):
        return first.as_outcome()
    return second.as_outcome()
