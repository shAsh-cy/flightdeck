"""UTC time text shared by the tool servers and the agents.

Times on the wire are UTC ISO 8601 strings with second precision ending in ``Z``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Final

UTC_FORMAT: Final = "%Y-%m-%dT%H:%M:%SZ"


def format_utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime(UTC_FORMAT)


def parse_utc(text: str) -> datetime:
    """Parse a UTC time; raises ValueError unless it ends in Z."""
    if not text.endswith("Z"):
        raise ValueError(f"not a UTC time ending in Z: {text!r}")
    return datetime.strptime(text, UTC_FORMAT).replace(tzinfo=UTC)
