"""What a regression test concluded. Shared by the SPRT and the sign test."""

from __future__ import annotations

from enum import IntEnum


class TestDecision(IntEnum):
    """Integer values so the vectorised SPRT can hold decisions in an int8 array."""

    __test__ = False  # not a pytest test class, despite the name

    NO_REGRESSION = -1
    """H0 accepted at the stated error rates."""
    UNDECIDED = 0
    """Not yet decided (SPRT continuing) or not enough evidence either way."""
    REGRESSION = 1
    """H0 rejected: the candidate is worse."""
