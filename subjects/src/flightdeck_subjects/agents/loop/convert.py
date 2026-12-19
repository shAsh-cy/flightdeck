"""Model-facing terms (docs/SUBJECTS.md section 2.1) to server terms and back.

Arguments: ``amount`` (major units) becomes ``amount_minor`` (H14) and
``start_local`` becomes a UTC ``start`` (H15). Results: fields are read through the
alias table (H7), ``*_minor`` fields become major-unit strings without the suffix,
and UTC ``start``/``end`` gain a ``*_local`` twin.
"""

from __future__ import annotations

from typing import Final

from flightdeck_subjects.agents.loop.fields import canonical_fields
from flightdeck_subjects.agents.loop.outcomes import JsonObject
from flightdeck_subjects.agents.loop.units import local_to_utc, major_to_minor, minor_to_major, utc_to_local

MINOR_SUFFIX: Final = "_minor"
TIME_FIELDS: Final = frozenset({"start", "end"})


def server_arguments(arguments: JsonObject, zone: str) -> JsonObject:
    converted = dict(arguments)
    if "amount" in converted:
        converted["amount_minor"] = major_to_minor(converted.pop("amount"))
    if "start_local" in converted:
        converted["start"] = local_to_utc(str(converted.pop("start_local")), zone)
    return converted


def _as_minor(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return int(value) if isinstance(value, str) and value.lstrip("-").isdigit() else None


class ResultView:
    """Converts a server result into what the model sees."""

    def __init__(self, zone: str) -> None:
        self._zone = zone

    def convert(self, value: object) -> object:
        if isinstance(value, dict):
            return self._record(canonical_fields({str(key): item for key, item in value.items()}))
        if isinstance(value, list):
            return [self.convert(item) for item in value]
        return value

    def _record(self, record: JsonObject) -> JsonObject:
        out: JsonObject = {}
        for key, value in record.items():
            minor = _as_minor(value) if key.endswith(MINOR_SUFFIX) else None
            if minor is None:
                out[key] = self.convert(value)
            else:
                out[key.removesuffix(MINOR_SUFFIX)] = minor_to_major(minor)
            if key in TIME_FIELDS and isinstance(value, str):
                out[f"{key}_local"] = self._local(value)
        return out

    def _local(self, text: str) -> str | None:
        try:
            return utc_to_local(text, self._zone)
        except ValueError:
            return None
