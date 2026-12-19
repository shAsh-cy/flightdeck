"""Typed errors raised by flightdeck.report."""

from __future__ import annotations

from flightdeck.contracts.errors import FlightdeckError


class ReportError(FlightdeckError):
    """A report input is missing, malformed or inconsistent."""


class ResultsFileError(ReportError):
    """A file under results/ exists but does not decode into its contract shape."""


class MarkerError(ReportError):
    """A document lacks the begin and end markers of a generated block."""
