"""Errors raised by the trajectory session."""

from __future__ import annotations

from flightdeck.contracts.errors import ConfigError


class SessionWiringError(ConfigError):
    """An exchange arrived for a channel the session has no pipeline for, or a
    frame was handed to the pipeline of another channel."""
