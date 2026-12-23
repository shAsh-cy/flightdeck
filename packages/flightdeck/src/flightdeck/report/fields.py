"""The fields in which two JSON values differ, each with both values, cut around the difference."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from flightdeck.report.text import as_mapping, compact, windows

MAX_FIELDS: Final[int] = 2
VALUE_LIMIT: Final[int] = 60
ABSENT: Final[str] = "absent"
_MISSING: Final = object()


@dataclass(frozen=True, slots=True)
class FieldDifference:
    path: str
    """For example "items[3].price_minor"."""
    base: str
    cand: str


def _leaf(path: str, base: object, cand: object) -> FieldDifference:
    texts = [ABSENT if value is _MISSING else compact(value) for value in (base, cand)]
    left, right = windows(texts[0], texts[1], VALUE_LIMIT)
    return FieldDifference(path, left, right)


def _mapping_differences(
    path: str, base: Mapping[str, object], cand: Mapping[str, object]
) -> Iterator[FieldDifference]:
    prefix = f"{path}." if path else ""
    for key in (*base, *(key for key in cand if key not in base)):
        yield from _walk(f"{prefix}{key}", base.get(key, _MISSING), cand.get(key, _MISSING))


def _records(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(item, dict) for item in value)


def _walk(path: str, base: object, cand: object) -> Iterator[FieldDifference]:
    if base == cand and type(base) is type(cand):
        return
    if isinstance(base, dict) and isinstance(cand, dict):
        yield from _mapping_differences(path, base, cand)
    elif isinstance(base, list) and isinstance(cand, list) and _records(base) and _records(cand):
        for index in range(max(len(base), len(cand))):
            left = base[index] if index < len(base) else _MISSING
            right = cand[index] if index < len(cand) else _MISSING
            yield from _walk(f"{path}[{index}]", left, right)
    else:
        yield _leaf(path, base, cand)


def field_differences(base: object, cand: object) -> tuple[FieldDifference, ...]:
    """The fields in which two JSON objects differ, in recorded order. Lists of objects are
    compared item by item; any other value is compared whole."""
    return tuple(_mapping_differences("", as_mapping(base), as_mapping(cand)))


def fields_clause(fields: Sequence[FieldDifference], limit: int = MAX_FIELDS) -> str:
    parts = [
        f"{field.path} is {field.base} in the baseline and {field.cand} in the candidate"
        for field in fields[:limit]
    ]
    extra = len(fields) - limit
    return "; ".join(parts) + (f"; and {extra} more" if extra > 0 else "")
