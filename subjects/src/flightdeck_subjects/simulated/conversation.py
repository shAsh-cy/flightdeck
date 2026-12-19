"""Reading an OpenAI-style chat request back into turns of tool calls and their envelopes.

The simulated model never reads prompts for meaning. All it takes from a request is
which tools are offered, how many assistant turns there were, and, for every tool call
it made, the ToolEnvelope the agent sent back.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from flightdeck_subjects.contracts import FINAL_STATUS_TOOL

__all__ = ["Call", "Conversation", "Envelope", "Exchange", "Turn", "parse_conversation", "parse_envelope"]

MALFORMED: Final = "malformed"


@dataclass(frozen=True, slots=True)
class Call:
    id: str
    name: str
    arguments: dict[str, object] | None
    """None when the arguments the agent saw were not a JSON object (for example cut
    in transit); the call still counts as an attempt at the step it was meant for."""


@dataclass(frozen=True, slots=True)
class Envelope:
    """A tool message's ToolEnvelope, reduced to what the policy needs."""

    ok: bool
    result: object = None
    kind: str | None = None
    """error.kind when ok is false."""
    complete: bool = True

    @property
    def succeeded(self) -> bool:
        return self.ok and self.complete


@dataclass(frozen=True, slots=True)
class Exchange:
    call: Call
    envelope: Envelope


@dataclass(frozen=True, slots=True)
class Turn:
    exchanges: tuple[Exchange, ...]


@dataclass(frozen=True, slots=True)
class Conversation:
    turn: int
    """Number of assistant messages in the request: the index of the turn being answered."""
    turns: tuple[Turn, ...]
    tools: frozenset[str] | None
    """Names of the function tools offered, or None if the request lists none."""

    def offers(self, tool: str) -> bool:
        return self.tools is None or tool in self.tools


def _text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [p.get("text") for p in content if isinstance(p, dict)]
        return "".join(p for p in parts if isinstance(p, str))
    return ""


def parse_envelope(content: object) -> Envelope:
    """A tool message's content as an Envelope. Anything unreadable is a malformed error."""
    try:
        value = json.loads(_text(content))
    except json.JSONDecodeError:
        return Envelope(ok=False, kind=MALFORMED)
    if not isinstance(value, dict) or not isinstance(value.get("ok"), bool):
        return Envelope(ok=False, kind=MALFORMED)
    error = value.get("error")
    kind = error.get("kind") if isinstance(error, dict) else None
    return Envelope(
        ok=value["ok"],
        result=value.get("result"),
        kind=str(kind) if kind is not None else (None if value["ok"] else MALFORMED),
        complete=value.get("complete") is not False,
    )


def _arguments(raw: object) -> dict[str, object] | None:
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw) if isinstance(raw, str) else None
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _calls(message: Mapping[str, object]) -> list[Call]:
    raw = message.get("tool_calls")
    calls: list[Call] = []
    for item in raw if isinstance(raw, list) else []:
        function = item.get("function") if isinstance(item, dict) else None
        if not isinstance(item, dict) or not isinstance(function, dict):
            continue
        name = function.get("name")
        if isinstance(name, str) and name != FINAL_STATUS_TOOL:
            calls.append(Call(str(item.get("id", "")), name, _arguments(function.get("arguments"))))
    return calls


def _tool_names(request: Mapping[str, object]) -> frozenset[str] | None:
    tools = request.get("tools")
    if not isinstance(tools, list):
        return None
    functions = [t.get("function") for t in tools if isinstance(t, dict)]
    return frozenset(f["name"] for f in functions if isinstance(f, dict) and isinstance(f.get("name"), str))


def _turns(messages: Sequence[object]) -> tuple[int, tuple[Turn, ...]]:
    assistant_turns = 0
    pending: list[list[Call]] = []
    replies: dict[str, Envelope] = {}
    for message in messages:
        if not isinstance(message, dict):
            continue
        if message.get("role") == "assistant":
            assistant_turns += 1
            pending.append(_calls(message))
        elif message.get("role") == "tool":
            replies[str(message.get("tool_call_id", ""))] = parse_envelope(message.get("content"))
    # A call without a tool message never ran as far as the model can tell; drop it.
    turns = tuple(
        Turn(tuple(Exchange(c, replies[c.id]) for c in calls if c.id in replies)) for calls in pending
    )
    return assistant_turns, turns


def parse_conversation(request: Mapping[str, object]) -> Conversation:
    messages = request.get("messages")
    turn, turns = _turns(messages if isinstance(messages, list) else [])
    return Conversation(turn=turn, turns=turns, tools=_tool_names(request))
