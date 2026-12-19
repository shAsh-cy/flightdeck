"""Canonical JSON: UTF-8, sorted keys, no insignificant whitespace, integers
unchanged, floats in shortest round-trip form. Every hash in Flightdeck is
computed over the output of ``canonical``.
"""

from __future__ import annotations

import math
from typing import Final

import msgspec

from flightdeck.contracts.errors import FlightdeckError

_ENCODER: Final = msgspec.json.Encoder(order="sorted")


class CanonicalError(FlightdeckError):
    """The value cannot be represented canonically (NaN, infinity, unsupported type)."""


_SCALARS: Final = (str, int, bool, type(None))


def _validate(value: object) -> None:
    """Accept only JSON types: no sets (unordered), no non-string keys, no NaN."""
    stack: list[object] = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, _SCALARS):
            continue
        if isinstance(item, float):
            if not math.isfinite(item):
                raise CanonicalError(f"non-finite float {item!r} has no canonical JSON form")
        elif isinstance(item, dict):
            if not all(isinstance(key, str) for key in item):
                raise CanonicalError("object keys must be strings")
            stack.extend(item.values())
        elif isinstance(item, list | tuple):
            stack.extend(item)
        else:
            raise CanonicalError(f"{type(item).__name__} is not a JSON type")


def canonical(value: object) -> bytes:
    """Encode ``value`` as canonical JSON bytes.

    msgspec encodes NaN as null and sets as arrays in iteration order, which
    would silently change a value or a hash; both are rejected instead. msgspec
    Structs are converted to builtins first.
    """
    if isinstance(value, msgspec.Struct):
        value = msgspec.to_builtins(value)
    _validate(value)
    return _ENCODER.encode(value)
