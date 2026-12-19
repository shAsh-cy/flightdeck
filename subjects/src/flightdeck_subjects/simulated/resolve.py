"""Script argument references (docs/SUBJECTS.md section 4.2).

A value is a literal, ``"$<n>.<dotted.path>"`` (a field of script step n's latest
successful result), or ``{"$select": {...}}`` (a choice among the items seen so far).
Anything that cannot be resolved becomes null, and the call goes out with it: a model
that lost a value still acts, and the consequences show up in the subject's state.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Final

__all__ = ["Resolver", "select"]

_REFERENCE: Final = re.compile(r"^\$(\d+)(?:\.(.+))?$")


def _walk(value: object, path: str | None) -> object:
    for segment in path.split(".") if path else []:
        if isinstance(value, dict):
            value = value.get(segment)
        elif isinstance(value, list) and segment.isdigit() and int(segment) < len(value):
            value = value[int(segment)]
        else:
            return None
    return value


def _number(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _sort_key(value: object) -> tuple[int, Decimal, str]:
    # Model-facing money is a decimal string ("12.50"), so numbers and numeric strings
    # compare as numbers; everything else compares by its JSON text, after them.
    number = _number(value)
    if number is not None:
        return (0, number, "")
    return (1, Decimal(0), json.dumps(value, sort_keys=True))


def _distinct(items: Sequence[Mapping[str, object]]) -> list[Mapping[str, object]]:
    seen: set[str] = set()
    out: list[Mapping[str, object]] = []
    for item in items:
        key = json.dumps(item, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def select(spec: Mapping[str, object], seen: Mapping[str, Sequence[Mapping[str, object]]]) -> object:
    """Choose among the items seen in results of ``spec["from"]``, in the order first seen."""
    items = _distinct(seen.get(str(spec.get("from")), ()))
    where = spec.get("where")
    if isinstance(where, dict):
        items = [i for i in items if all(i.get(k) == v for k, v in where.items())]
    order_by = spec.get("order_by")
    if isinstance(order_by, str):
        items = [i for i in items if order_by in i]
        items.sort(key=lambda i: _sort_key(i[order_by]), reverse=spec.get("desc") is True)
    raw_limit = spec.get("limit", 1)
    limit = raw_limit if isinstance(raw_limit, int) and raw_limit > 0 else 1
    field = spec.get("field")
    chosen = items[:limit]
    values = [i.get(field) for i in chosen] if isinstance(field, str) else [dict(i) for i in chosen]
    if limit == 1:
        return values[0] if values else None
    return values


@dataclass(frozen=True, slots=True)
class Resolver:
    """Resolves script arguments against what the conversation has shown so far."""

    result_of: Callable[[int], object]
    """The latest successful result of a script step, or None."""
    seen: Mapping[str, Sequence[Mapping[str, object]]]
    """Items seen so far in results of each tool, in order."""

    def resolve(self, value: object) -> object:
        if isinstance(value, str):
            match = _REFERENCE.match(value)
            return _walk(self.result_of(int(match.group(1))), match.group(2)) if match else value
        if isinstance(value, Mapping):
            spec = value.get("$select") if len(value) == 1 else None
            if isinstance(spec, Mapping):
                return select(spec, self.seen)
            return {str(k): self.resolve(v) for k, v in value.items()}
        if isinstance(value, list | tuple):
            return [self.resolve(v) for v in value]
        return value

    def arguments(self, arguments: Mapping[str, object]) -> dict[str, object]:
        return {str(k): self.resolve(v) for k, v in arguments.items()}
