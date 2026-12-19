"""Errors raised by the cassette package, beyond those in flightdeck.contracts.errors."""

from __future__ import annotations

from flightdeck.contracts.errors import CassetteError, ConfigError


class UnsupportedModeError(ConfigError):
    """The cassette mode is not available (``explore`` is P2)."""


class StageInputError(ConfigError):
    """A cassette mode was asked for without the writer or reader it needs."""


class ReplayUpstreamError(CassetteError):
    """A request reached the upstream of a strict replay, which has no dependency."""
