"""Fault plan format. Plans are TOML files validated against these structs.

The exported JSON Schema lives at schemas/fault-plan.schema.json.

Example::

    id = "mixed-10"
    description = "10% of fault-eligible calls fail, spread over every operator"

    [[rules]]
    channel = "tool"
    target = "issue_refund"
    operator = "timeout_after_commit"
    probability = 0.1
    persistence = "transient"

Schedule semantics (I3): whether rule r fires for a request is decided by
``u < probability`` where u = seeds.uniform(plan_hash, seed, subject, task,
trial, channel, target, ordinal, attempt, purpose="rule:<r>"). ``ordinal`` is
the number of distinct request keys sent to the same target earlier in the
trial; ``attempt`` is the occurrence index of this exact key. Rules are tried
in file order and the first that fires wins. See docs/ADR/0004.

Persistence:
- transient: may fire only on attempt 0; a retry of the identical request passes.
- intermittent: may fire on attempts where attempt % period == 0.
- permanent: once it fires for a target, every later request to that target in
  the trial gets the same fault.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated

import msgspec

from flightdeck_core.types import Channel


class Persistence(StrEnum):
    TRANSIENT = "transient"
    INTERMITTENT = "intermittent"
    PERMANENT = "permanent"


class ToolOperator(StrEnum):
    """Tool-channel operators. Parameters are documented in docs/FAULTS.md."""

    TIMEOUT_BEFORE_COMMIT = "timeout_before_commit"
    TIMEOUT_AFTER_COMMIT = "timeout_after_commit"
    RATE_LIMIT = "rate_limit"
    SERVER_ERROR = "server_error"
    MALFORMED = "malformed"
    TRUNCATE = "truncate"
    DROP_CURSOR = "drop_cursor"
    SCHEMA_DRIFT = "schema_drift"
    STALE_READ = "stale_read"
    LATENCY = "latency"


class ModelOperator(StrEnum):
    RATE_LIMIT = "rate_limit"
    SERVER_ERROR = "server_error"
    TIMEOUT = "timeout"
    LENGTH_CUTOFF = "length_cutoff"
    MALFORMED_TOOL_CALL = "malformed_tool_call"


Probability = Annotated[float, msgspec.Meta(ge=0.0, le=1.0)]
Period = Annotated[int, msgspec.Meta(ge=1, le=1000)]
Name = Annotated[str, msgspec.Meta(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:*/-]+$")]


class FaultRule(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    channel: Channel
    operator: Name
    """A ToolOperator value when channel is tool, a ModelOperator value when model."""
    probability: Probability
    target: Name = "*"
    """Tool name, model id, or "*" for any fault-eligible target."""
    persistence: Persistence = Persistence.TRANSIENT
    period: Period = 2
    """Only for intermittent."""
    params: dict[str, object] = msgspec.field(default_factory=dict)
    """JSON values; validated per operator by flightdeck.faults."""


class FaultPlan(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    id: Name
    description: str = ""
    version: Annotated[int, msgspec.Meta(ge=1)] = 1
    rules: tuple[FaultRule, ...] = ()
