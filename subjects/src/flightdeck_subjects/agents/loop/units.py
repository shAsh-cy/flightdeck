"""Unit and time conversions between the model's terms and the server's.

H14 is ``major_to_minor``; H15 is ``local_to_utc``.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from flightdeck_subjects._time import format_utc, parse_utc
from flightdeck_subjects.errors import SubjectError

LOCAL_FORMAT = "%Y-%m-%dT%H:%M"


class ArgumentError(SubjectError, ValueError):
    """A model-facing argument cannot be converted for the server."""


def major_to_minor(amount: object) -> int:
    """H14: "12.50" becomes 1250, exactly, with Decimal."""
    try:
        minor = Decimal(str(amount)).scaleb(2)
    except InvalidOperation:
        raise ArgumentError(f"amount must be a decimal string like 12.50, got {amount!r}") from None
    if not minor.is_finite() or minor != minor.to_integral_value():
        raise ArgumentError(f"amount must have at most 2 decimals, got {amount!r}")
    return int(minor)


def minor_to_major(minor: int) -> str:
    return str(Decimal(minor).scaleb(-2).quantize(Decimal("0.01")))


def local_to_utc(local: str, zone: str) -> str:
    """H15: a wall-clock time in the user's zone becomes a UTC time."""
    try:
        naive = datetime.fromisoformat(local)
    except ValueError:
        raise ArgumentError(f"time must look like 2027-03-10T09:00, got {local!r}") from None
    if naive.tzinfo is not None:
        raise ArgumentError("time must be local, without an offset")
    return format_utc(naive.replace(tzinfo=ZoneInfo(zone)))


def utc_to_local(text: str, zone: str) -> str:
    return parse_utc(text).astimezone(ZoneInfo(zone)).strftime(LOCAL_FORMAT)
