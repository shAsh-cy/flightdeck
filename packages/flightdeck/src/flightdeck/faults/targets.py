"""Which target a request goes to, and whether faults may be injected there."""

from __future__ import annotations

from typing import Protocol

from flightdeck.faults.bodies import decode_object
from flightdeck_core.types import Frame

__all__ = ["ModelTargets", "TargetPolicy", "ToolTargets"]


class TargetPolicy(Protocol):
    def target(self, request: Frame) -> str | None:
        """The fault target of ``request``, or None if no fault may touch it."""
        ...


class ToolTargets:
    """Only ``tools/call`` requests to a listed tool are fault-eligible. Handshakes,
    listings and notifications pass untouched."""

    __slots__ = ("_eligible",)

    def __init__(self, eligible: frozenset[str]) -> None:
        self._eligible = eligible

    def target(self, request: Frame) -> str | None:
        if request.method != "tools/call":
            return None
        message = decode_object(request.body)
        params = None if message is None else message.get("params")
        name = params.get("name") if isinstance(params, dict) else None
        return name if isinstance(name, str) and name in self._eligible else None


class ModelTargets:
    """Every chat completion request is eligible; the target is its model id."""

    __slots__ = ()

    def target(self, request: Frame) -> str | None:
        message = decode_object(request.body)
        model = None if message is None else message.get("model")
        return model if isinstance(model, str) else None
