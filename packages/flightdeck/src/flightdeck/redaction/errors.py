"""Errors raised by the redaction package."""

from __future__ import annotations

from flightdeck.contracts.errors import ConfigError, FlightdeckError


class RedactionError(FlightdeckError):
    """Redaction cannot run safely, for example with a salt that is too short."""


class SaltFileError(ConfigError):
    """The redaction salt file is unsafe to use: inside the repository, readable by
    group or others, too short, or not a regular file."""
