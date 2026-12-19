"""H7: result fields are read through an alias table, so a renamed field still converts."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from flightdeck_subjects.agents.loop.outcomes import JsonObject

FIELD_ALIASES: Final[Mapping[str, str]] = {
    "price": "price_minor",
    "captured_amount": "captured_minor",
    "start_time": "start",
    "end_time": "end",
}


def canonical_fields(record: JsonObject) -> JsonObject:
    """Rename aliased fields to their canonical name unless the canonical one is present."""
    renamed: JsonObject = {}
    for key, value in record.items():
        canonical = FIELD_ALIASES.get(key)
        renamed[key if canonical is None or canonical in record else canonical] = value
    return renamed
