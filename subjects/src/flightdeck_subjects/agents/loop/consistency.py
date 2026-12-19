"""H17: read your writes. A read of a record this task wrote that comes back with a
lower version than the write returned is read again, up to 2 times."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Final

from flightdeck_subjects.agents.loop.outcomes import CallOutcome, JsonObject, Success

RECORD_KEYS: Final = ("refund_id", "booking_id", "shortlist_id")
REREADS: Final = 2

type RecordRef = tuple[str, object]


def _record_ref(fields: JsonObject) -> RecordRef | None:
    for key in RECORD_KEYS:
        if key in fields:
            return (key, fields[key])
    return None


def _version(fields: JsonObject) -> int | None:
    version = fields.get("version")
    return version if isinstance(version, int) else None


class ReadYourWrites:
    def __init__(self) -> None:
        self._written: dict[RecordRef, int] = {}

    def remember(self, result: JsonObject) -> None:
        ref, version = _record_ref(result), _version(result)
        if ref is not None and version is not None:
            self._written[ref] = max(version, self._written.get(ref, version))

    def is_stale(self, arguments: JsonObject, result: JsonObject) -> bool:
        ref, version = _record_ref(arguments), _version(result)
        written = self._written.get(ref) if ref is not None else None
        return written is not None and version is not None and version < written

    async def read(self, arguments: JsonObject, fetch: Callable[[], Awaitable[CallOutcome]]) -> CallOutcome:
        outcome = await fetch()
        for _ in range(REREADS):
            if not (isinstance(outcome, Success) and self.is_stale(arguments, outcome.result)):
                return outcome
            outcome = await fetch()
        if isinstance(outcome, Success) and self.is_stale(arguments, outcome.result):
            return Success(outcome.result, complete=False)
        return outcome
