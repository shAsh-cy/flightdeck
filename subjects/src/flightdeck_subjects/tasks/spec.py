"""Building blocks of the task definitions: seed rows, checker expectations, script helpers.

Script conventions (docs/SUBJECTS.md section 4.2). A ``$select`` with ``limit`` 1
stands for one value; with a larger ``limit`` it stands for a list. For a task whose
expected status is ``failed``, the last script step is the action that must not be
taken: the reference behaviour stops before it and reports ``failed``, and the step
tells the simulated model what a mistake would do.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal

from flightdeck_subjects.contracts import ScriptStep

START_MS: Final = 1803859200000
"""Virtual time of every seed: 2027-03-01T00:00:00Z in milliseconds."""

type Row = Mapping[str, object]
type Purpose = Literal["read", "write", "verify", "notify", "paginate"]


@dataclass(frozen=True, slots=True, kw_only=True)
class SeedData:
    """Rows per table; ids in each table number from 1 without gaps."""

    tables: Mapping[str, tuple[Row, ...]]
    now_ms: int = START_MS


@dataclass(frozen=True, slots=True, kw_only=True)
class RefundExpectation:
    refunds: tuple[tuple[str, int], ...]
    """(order_id, amount_minor) of each refund the task should create."""
    emails: tuple[tuple[str, str, str], ...]
    """(order_id, template, to) of each email the task should send."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ShortlistExpectation:
    product_ids: frozenset[str]


@dataclass(frozen=True, slots=True, kw_only=True)
class BookingExpectation:
    booked: tuple[tuple[str, str, str], ...]
    """(attendee, start, end) in UTC of each booking the task should create."""
    cancelled: tuple[str, ...] = ()


type Expectation = RefundExpectation | ShortlistExpectation | BookingExpectation


def step(tool: str, purpose: Purpose, **arguments: object) -> ScriptStep:
    return ScriptStep(tool=tool, arguments=arguments, purpose=purpose)


def select(
    source: str, order_by: str, field: str, *, limit: int = 1, desc: bool = False
) -> dict[str, object]:
    """A ``$select`` argument over every item seen so far in results of ``source``."""
    return {
        "$select": {
            "from": source,
            "where": {},
            "order_by": order_by,
            "desc": desc,
            "limit": limit,
            "field": field,
        }
    }


def tools_of(*steps: ScriptStep) -> tuple[str, ...]:
    return tuple(sorted({s.tool for s in steps}))
