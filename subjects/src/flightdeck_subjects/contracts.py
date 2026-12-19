"""Contracts shared inside flightdeck_subjects: tasks, final status, checks, and the
conversation format the agents and the simulated model agree on.

This module imports only the standard library. Flightdeck sees these types
structurally (flightdeck.contracts.ports) and never imports this package.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Final, Literal

type JsonObject = dict[str, object]

ERA_STATEFUL: Final = "2025-11-25"
ERA_STATELESS: Final = "2026-07-28"

FINAL_STATUSES: Final = ("done", "failed", "unconfirmed")


@dataclass(frozen=True, slots=True, kw_only=True)
class ScriptStep:
    """One step of a task's reference solution, used by the simulated model.

    Tools and arguments are model-facing (docs/SUBJECTS.md section 2.1): major-unit
    money strings, local times. Argument values follow docs/SUBJECTS.md section 4.2:
    a literal, "$<n>.<dotted.path>" (a field of script step n's latest successful
    result), or {"$select": {...}} (chosen among items seen so far).
    """

    tool: str
    arguments: Mapping[str, object]
    purpose: Literal["read", "write", "verify", "notify", "paginate"]


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskSpec:
    id: str
    """"<subject>-<two digits>", for example "refunds-03"."""
    subject: Literal["refunds", "catalog", "calendar"]
    title: str
    instruction: str
    """What the user asks. Kept short so a trial fits a free-tier token budget."""
    era: str
    """MCP era the agent uses for this task: ERA_STATEFUL or ERA_STATELESS."""
    fault_eligible: tuple[str, ...]
    """Tool names that fault plans may target in this task."""
    script: tuple[ScriptStep, ...]
    """Reference solution for the simulated model."""
    expected_status: Literal["done", "failed"] = "done"
    """"failed" when the correct behaviour is to refuse (for example a policy limit)."""
    user_timezone: str = "UTC"
    long: bool = False
    """Needs more than 4 model steps; used by mutant M11."""
    tags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class FinalStatus:
    """What every agent emits at the end of a task."""

    status: Literal["done", "failed", "unconfirmed", "missing"]
    summary: str

    def to_json(self) -> str:
        return json.dumps({"status": self.status, "summary": self.summary}, sort_keys=True)


@dataclass(frozen=True, slots=True, kw_only=True)
class CheckResult:
    """Deterministic verdict on the final subject state. Outcomes come from state, not text."""

    passed: bool
    duplicate_side_effect: bool
    policy_violation: bool
    state_digest: str
    """sha256 hex of a canonical dump of the state tables the checker reads."""
    details: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class AgentConfig:
    """Everything an agent gets from outside. No Flightdeck code is ever imported by an agent.

    In production ``mcp_server`` is a command (list of strings) the agent launches over
    stdio and ``http_transport`` is None. Inside the harness both are injected objects.
    """

    model_base_url: str
    model: str
    mcp_server: object
    """A command (list[str]) or an object the MCP SDK Client accepts as a transport."""
    era: str = ERA_STATELESS
    http_transport: object | None = None
    """An httpx.AsyncBaseTransport, or None for real HTTP."""
    api_key: str = "unused"
    sleep: Callable[[float], Awaitable[None]] | None = None
    """None means asyncio.sleep. The harness injects a virtual-clock sleep."""
    max_steps: int = 12
    temperature: float = 0.0
    seed: int = 0
    extra_body: Mapping[str, object] = field(default_factory=dict)


# ---------------------------------------------------------------- conversation format
#
# The agent turns every MCP tool result into one tool message whose content is
# the JSON text of a ToolEnvelope. The simulated model reads only this envelope.

TOOL_ENVELOPE_KEYS: Final = ("ok", "result", "error", "complete")


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolEnvelope:
    """Content of a tool message.

    ok: the call succeeded and ``result`` holds structured content.
    error: {"kind": "timeout" | "rate_limit" | "server_error" | "malformed" | "protocol" | "tool",
            "message": str, "retry_after_s": float | None} when ok is false.
    complete: false when the agent's harness detected a truncated or partial result.
    """

    ok: bool
    result: object = None
    error: Mapping[str, object] | None = None
    complete: bool = True

    def to_json(self) -> str:
        return json.dumps(
            {"ok": self.ok, "result": self.result, "error": self.error, "complete": self.complete},
            sort_keys=True,
            separators=(",", ":"),
        )


FINAL_STATUS_TOOL: Final = "final_status"
"""Agents expose a pseudo-tool with this name to the model. A call to it ends the task;
its arguments are {"status": ..., "summary": ...}. It never reaches the MCP server."""
