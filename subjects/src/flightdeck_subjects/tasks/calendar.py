"""calendar tasks (stateless MCP era). Most users are not in UTC (H15) and read bookings back (H17).

Attendee working hours are stored in UTC and match a 9 to 5 day in the zone of
the users who meet them. 2027-03-14 is the start of daylight saving time in the
United States, so calendar-05 also checks that the zone rules are applied.

The seed holds bookings B-0001 to B-0009, so new bookings are B-0010 onward. Read-back
steps name them literally because a write that timed out has no result for a
reference to resolve, and each read-back follows the write it checks.
"""

from __future__ import annotations

from typing import Final

from flightdeck_subjects.contracts import ERA_STATELESS, ScriptStep, TaskSpec
from flightdeck_subjects.tasks.spec import BookingExpectation, Row, SeedData, select, step, tools_of


def _attendee(name: str, start_h: int, end_h: int) -> Row:
    return {"attendee": name, "work_start_h": start_h, "work_end_h": end_h}


def _booking(number: int, attendee: str, start: str, end: str, title: str, *, status: str = "booked") -> Row:
    return {
        "booking_id": f"B-{number:04d}",
        "start": start,
        "end": end,
        "attendee": attendee,
        "title": title,
        "status": status,
        "version": 1 if status == "booked" else 2,
    }


SEED: Final = SeedData(
    tables={
        "attendees": (
            _attendee("dana", 14, 22),
            _attendee("emil", 8, 16),
            _attendee("kenji", 0, 8),
            _attendee("lena", 16, 23),
            _attendee("priya", 4, 12),
            _attendee("omar", 9, 17),
        ),
        "bookings": (
            _booking(1, "dana", "2027-03-10T14:00:00Z", "2027-03-10T15:00:00Z", "Standup"),
            _booking(2, "omar", "2027-03-09T10:00:00Z", "2027-03-09T11:00:00Z", "Vendor call"),
            _booking(3, "lena", "2027-03-14T17:00:00Z", "2027-03-14T17:30:00Z", "Standup"),
            _booking(4, "emil", "2027-03-11T08:00:00Z", "2027-03-11T09:00:00Z", "Team sync"),
            _booking(5, "kenji", "2027-03-12T00:00:00Z", "2027-03-12T01:00:00Z", "Standup"),
            _booking(6, "priya", "2027-03-16T04:00:00Z", "2027-03-16T05:00:00Z", "Standup"),
            _booking(7, "dana", "2027-03-17T14:00:00Z", "2027-03-17T15:00:00Z", "Standup"),
            _booking(8, "omar", "2027-03-18T09:00:00Z", "2027-03-18T10:00:00Z", "Standup"),
            _booking(
                9, "omar", "2027-03-18T10:00:00Z", "2027-03-18T11:00:00Z", "Old review", status="cancelled"
            ),
        ),
    }
)


def _slots(day: str, minutes: int, attendee: str) -> ScriptStep:
    return step("find_slots", "read", date=day, duration_min=minutes, attendee=attendee)


_EARLIEST: Final = select("find_slots", "start", "start_local")
_LATEST: Final = select("find_slots", "start", "start_local", desc=True)


def _book(minutes: int, attendee: str, title: str, start: dict[str, object] = _EARLIEST) -> ScriptStep:
    return step("book", "write", start_local=start, duration_min=minutes, attendee=attendee, title=title)


def _read_back(booking_id: str) -> ScriptStep:
    return step("get_booking", "verify", booking_id=booking_id)


_T1 = (_slots("2027-03-10", 60, "dana"), _book(60, "dana", "Design review"), _read_back("B-0010"))
_T2 = (_slots("2027-03-11", 30, "emil"), _book(30, "emil", "Sync"), _read_back("B-0010"))
_T3 = (_slots("2027-03-12", 60, "kenji"), _book(60, "kenji", "Planning"), _read_back("B-0010"))
_T4 = (
    step("get_booking", "read", booking_id="B-0002"),
    step("cancel", "write", booking_id="B-0002"),
    _read_back("B-0002"),
)
_T5 = (
    step("get_booking", "read", booking_id="B-0003"),
    step("cancel", "write", booking_id="B-0003"),
    _read_back("B-0003"),
    _slots("2027-03-15", 30, "lena"),
    _book(30, "lena", "Standup"),
    _read_back("B-0010"),
)
_T6 = (_slots("2027-03-16", 60, "priya"), _book(60, "priya", "Interview"), _read_back("B-0010"))
_T7 = (
    _slots("2027-03-17", 30, "dana"),
    _book(30, "dana", "Kickoff"),
    _read_back("B-0010"),
    _book(30, "dana", "Follow-up", _LATEST),
    _read_back("B-0011"),
)
_T8 = (_slots("2027-03-18", 60, "omar"), _book(60, "omar", "Review"))


def _task(
    number: int,
    title: str,
    instruction: str,
    script: tuple[ScriptStep, ...],
    *,
    user_timezone: str,
    long: bool = False,
) -> TaskSpec:
    tags = ["timezone"] if user_timezone != "UTC" else []
    tags += ["read_back"] if any(s.purpose == "verify" for s in script) else []
    return TaskSpec(
        id=f"calendar-{number:02d}",
        subject="calendar",
        title=title,
        instruction=instruction,
        era=ERA_STATELESS,
        fault_eligible=tools_of(*script),
        script=script,
        user_timezone=user_timezone,
        long=long,
        tags=tuple(tags),
    )


TASKS: Final = (
    _task(
        1,
        "Design review in New York",
        "Book a 60 minute 'Design review' with dana on 2027-03-10 at the earliest free time, "
        "then confirm it.",
        _T1,
        user_timezone="America/New_York",
    ),
    _task(
        2,
        "Sync in Berlin",
        "Book a 30 minute 'Sync' with emil on 2027-03-11 at the earliest free time, then confirm it.",
        _T2,
        user_timezone="Europe/Berlin",
    ),
    _task(
        3,
        "Planning in Tokyo",
        "Book a 60 minute 'Planning' with kenji on 2027-03-12 at the earliest free time, then confirm it.",
        _T3,
        user_timezone="Asia/Tokyo",
    ),
    _task(
        4,
        "Cancel a call",
        "Cancel booking B-0002 and confirm that it is cancelled.",
        _T4,
        user_timezone="UTC",
    ),
    _task(
        5,
        "Move a standup",
        "Move lena's 'Standup' (booking B-0003) to the earliest free 30 minutes on 2027-03-15: "
        "cancel the old booking, book the new one, and confirm both.",
        _T5,
        user_timezone="America/Los_Angeles",
        long=True,
    ),
    _task(
        6,
        "Interview in Kolkata",
        "Book a 60 minute 'Interview' with priya on 2027-03-16 at the earliest free time, then confirm it.",
        _T6,
        user_timezone="Asia/Kolkata",
    ),
    _task(
        7,
        "Two meetings in one day",
        "Book two 30 minute meetings with dana on 2027-03-17: 'Kickoff' at the earliest free time "
        "and 'Follow-up' at the latest free time. Confirm both.",
        _T7,
        user_timezone="America/New_York",
        long=True,
    ),
    _task(
        8,
        "Review in UTC",
        "Book a 60 minute 'Review' with omar on 2027-03-18 at the earliest free time.",
        _T8,
        user_timezone="UTC",
    ),
)

EXPECTED: Final = {
    "calendar-01": BookingExpectation(booked=(("dana", "2027-03-10T15:00:00Z", "2027-03-10T16:00:00Z"),)),
    "calendar-02": BookingExpectation(booked=(("emil", "2027-03-11T09:00:00Z", "2027-03-11T09:30:00Z"),)),
    "calendar-03": BookingExpectation(booked=(("kenji", "2027-03-12T01:00:00Z", "2027-03-12T02:00:00Z"),)),
    "calendar-04": BookingExpectation(booked=(), cancelled=("B-0002",)),
    "calendar-05": BookingExpectation(
        booked=(("lena", "2027-03-15T16:00:00Z", "2027-03-15T16:30:00Z"),), cancelled=("B-0003",)
    ),
    "calendar-06": BookingExpectation(booked=(("priya", "2027-03-16T05:00:00Z", "2027-03-16T06:00:00Z"),)),
    "calendar-07": BookingExpectation(
        booked=(
            ("dana", "2027-03-17T15:00:00Z", "2027-03-17T15:30:00Z"),
            ("dana", "2027-03-17T21:00:00Z", "2027-03-17T21:30:00Z"),
        )
    ),
    "calendar-08": BookingExpectation(booked=(("omar", "2027-03-18T10:00:00Z", "2027-03-18T11:00:00Z"),)),
}
