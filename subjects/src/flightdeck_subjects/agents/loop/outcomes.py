"""What one call on either channel can come back as."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

type JsonObject = dict[str, object]
type ErrorKind = Literal["timeout", "rate_limit", "server_error", "malformed", "protocol", "tool"]


@dataclass(frozen=True, slots=True)
class Success:
    result: JsonObject
    complete: bool = True
    """False when the harness saw a truncated or partial result."""


@dataclass(frozen=True, slots=True)
class Failure:
    kind: ErrorKind
    message: str
    retry_after_s: float | None = None


type CallOutcome = Success | Failure
