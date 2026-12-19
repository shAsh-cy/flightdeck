"""The two kinds of operator and the table that maps operator names to strategies.

Pre-commit operators answer instead of the dependency (the request is never sent).
Post-commit operators let the request through and transform the response.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Protocol

from flightdeck_core.types import Frame, InjectedFault

__all__ = ["Exchange", "FailOperator", "OperatorTable", "ResponseOperator"]


def _no_history() -> Mapping[int, Frame]:
    return MappingProxyType({})


@dataclass(frozen=True, slots=True)
class Exchange:
    """A request with the response the dependency gave, as a post-commit operator sees it."""

    request: Frame
    response: Frame
    occurrence: int = 0
    """Occurrence index of the request key in the trial."""
    earlier: Mapping[int, Frame] = field(default_factory=_no_history)
    """Responses to earlier occurrences of the same request key, by occurrence."""


class FailOperator(Protocol):
    """Renders the response the client receives in place of the dependency's."""

    def render(self, request: Frame, fault: InjectedFault) -> Frame:
        """The response frame, without ``faults`` set: the renderer attaches the fault."""
        ...


class ResponseOperator(Protocol):
    """Transforms a real response. Returning None means the operator does not apply,
    so the fault does not fire and is not recorded."""

    def apply(self, exchange: Exchange, fault: InjectedFault) -> Frame | None: ...


@dataclass(frozen=True, slots=True)
class OperatorTable:
    """Every operator of one channel, split by when it acts."""

    fail: Mapping[str, FailOperator]
    respond: Mapping[str, ResponseOperator]

    def is_pre_commit(self, operator: str) -> bool:
        return operator in self.fail
