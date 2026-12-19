"""Process exit codes for every flightdeck subcommand. Documented in docs/CLI.md."""

from __future__ import annotations

from enum import IntEnum


class ExitCode(IntEnum):
    """Exit codes. ``gate`` uses 0 to 3 with the meanings below; others use OK, ERROR,
    USAGE, RESUMABLE and FOUND_PROBLEMS."""

    OK = 0
    """Success. For ``gate``: pass."""
    REGRESSION = 1
    """``gate`` only: a regression was detected."""
    INCONCLUSIVE = 2
    """``gate`` only: budget exhausted before a decision. Never reported as pass."""
    ERROR = 3
    """An error that is not the subject's fault (bad input, infrastructure)."""
    USAGE = 64
    """Invalid command-line usage."""
    RESUMABLE = 75
    """Stopped at a quota limit or interrupt; rerun with --resume to continue."""
    FOUND_PROBLEMS = 4
    """``doctor``, ``replay`` and the cassette scanner: problems were found and reported."""
