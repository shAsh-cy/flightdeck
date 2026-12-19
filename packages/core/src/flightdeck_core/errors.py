"""Typed exceptions raised by flightdeck-core.

Every error this package raises on purpose derives from FlightdeckCoreError, so
a caller at a process boundary can tell infrastructure faults in the interceptor
core apart from bugs elsewhere.
"""

from __future__ import annotations

__all__ = [
    "FlightdeckCoreError",
    "FramingError",
    "MessageTooLargeError",
    "PipelineConfigError",
    "TransportClosedError",
]


class FlightdeckCoreError(Exception):
    """Base class for errors raised by flightdeck-core."""


class FramingError(FlightdeckCoreError):
    """A message cannot be framed, for example it contains the line separator."""


class MessageTooLargeError(FramingError):
    """A message exceeds the transport's size limit before its separator was seen."""


class TransportClosedError(FlightdeckCoreError):
    """The transport was closed, or the other end went away, before the operation finished."""


class PipelineConfigError(FlightdeckCoreError, ValueError):
    """Pipeline stages were given in slots that are unknown, out of order or incomplete."""
