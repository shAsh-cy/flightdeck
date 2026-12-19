"""Counter-based randomness. There is no PRNG state anywhere in Flightdeck.

Every random choice is ``uniform(*coordinates)``: blake2b over the canonical
JSON of the coordinates, 8 bytes, mapped to [0, 1). The same coordinates always
give the same number, whatever order trials run in (invariant I3).
"""

from __future__ import annotations

import hashlib
from typing import Final

from flightdeck.canonical.json import canonical

_SCALE: Final[float] = 2.0**-64


def uniform(*coordinates: str | int | float | bool | None) -> float:
    """Map coordinates to a float in [0, 1).

    Callers pass, in this order: plan_hash, seed, subject, task, trial, channel,
    step, attempt, purpose. ``step`` is a target-relative ordinal on the fault
    path (docs/ADR/0004-fault-coordinates.md).
    """
    digest = hashlib.blake2b(canonical(list(coordinates)), digest_size=8).digest()
    return int.from_bytes(digest, "big") * _SCALE


def choice_index(u: float, n: int) -> int:
    """Turn a uniform draw into an index in range(n)."""
    if n <= 0:
        raise ValueError("choice_index needs n >= 1")
    return min(int(u * n), n - 1)
