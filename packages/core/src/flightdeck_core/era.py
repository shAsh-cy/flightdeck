"""Decide which MCP protocol era a message belongs to (interceptor.md section 1.2).

The stateful era is a property of the session: once a client sends
``initialize`` with a handshake version, every later message belongs to it. The
stateless era is a property of each message: it carries its protocol version in
``params._meta``.
"""

from __future__ import annotations

from flightdeck_core.framing import HANDSHAKE_VERSIONS, FrameInfo
from flightdeck_core.types import Era, FrameKind

__all__ = ["EraTracker"]

_STATELESS_VERSION = Era.MCP_2026_07_28.value


class EraTracker:
    """Tracks the era of one MCP session. Create one per session; not shared.

    A message that names neither era (no ``initialize`` seen yet and no
    ``_meta`` protocol version) is treated as 2025-11-25. The stateless era
    requires every request to carry ``_meta``, so such a message can only be
    valid in the stateful era; if it is not valid there either, the server
    rejects it, and the proxy only forwards it.

    A message whose ``_meta`` version differs from the settled era is reported
    with its own era: the server, not the proxy, answers it with the
    version-mismatch error, and the record should show what the client sent.
    """

    __slots__ = ("_settled",)

    def __init__(self) -> None:
        self._settled: Era | None = None

    @property
    def settled(self) -> Era | None:
        """The session era, once an initialize request settled it."""
        return self._settled

    def observe(self, info: FrameInfo) -> Era:
        """Record a client message and return the era it belongs to."""
        if info.method == "initialize" and info.kind is FrameKind.REQUEST:
            if info.handshake_version in HANDSHAKE_VERSIONS:
                self._settled = Era.MCP_2025_11_25
            return Era.MCP_2025_11_25
        if info.era_hint == _STATELESS_VERSION:
            return Era.MCP_2026_07_28
        # Unknown _meta versions fall through: the server decides what they mean.
        return self._settled or Era.MCP_2025_11_25
