"""Seeded counter-based generators (docs/ADR/0010-monte-carlo-randomness.md).

The Philox key is derived from the master seed and the coordinates of the
computation (cell, chunk, statistic). Two computations with different
coordinates draw independent streams, and a computation's numbers do not depend
on how many other computations ran before it or in which process.
"""

from __future__ import annotations

import hashlib
import json

import numpy as np

type Coordinate = str | int | float


def philox(seed: int, *coordinates: Coordinate) -> np.random.Generator:
    """A Generator keyed by (seed, *coordinates). No global state is read or written."""
    # JSON of a list is an unambiguous encoding of mixed str/int/float tuples, so
    # ("a", 1) and ("a1",) cannot collide. 16 bytes fill Philox's 128-bit key.
    payload = json.dumps([seed, *coordinates], separators=(",", ":")).encode()
    digest = hashlib.blake2b(payload, digest_size=16).digest()
    key = np.frombuffer(digest, dtype=np.uint64).copy()
    return np.random.Generator(np.random.Philox(key=key))
