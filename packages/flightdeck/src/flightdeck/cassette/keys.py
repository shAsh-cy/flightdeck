"""Request keys: sha256 over the channel and the canonical normalised request."""

from __future__ import annotations

from typing import Final

from flightdeck.canonical.hashing import request_key
from flightdeck.cassette.normalise import normalise
from flightdeck_core.types import Channel, Frame, FrameKind

__all__ = ["KEYED_KINDS", "key_for", "key_of"]

KEYED_KINDS: Final[frozenset[FrameKind]] = frozenset({FrameKind.REQUEST, FrameKind.NOTIFICATION})
"""Frames that get a request key. Unknown frames have none (key ""), as the
Context and StepRecord contracts say; replay matches them on their exact bytes."""


def key_for(channel: Channel, redacted_frame: Frame) -> str:
    """The request key of a redacted request: sha256(channel, NUL, canonical(normalise(frame)))."""
    return request_key(channel, normalise(channel, redacted_frame))


def key_of(channel: Channel, redacted_frame: Frame) -> str:
    """The key a trajectory records for this frame: key_for for requests and
    notifications, "" for everything else."""
    return key_for(channel, redacted_frame) if redacted_frame.kind in KEYED_KINDS else ""
