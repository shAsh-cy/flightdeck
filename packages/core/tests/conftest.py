"""Shared test doubles for flightdeck-core.

Exposed through the session-scoped ``kit`` fixture because the repository runs
pytest with --import-mode=importlib, where test modules cannot import each
other or this file by name.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest

from flightdeck_core.framing import make_frame
from flightdeck_core.jsonrpc import error_response
from flightdeck_core.types import (
    FORWARD,
    Channel,
    Context,
    Decision,
    Direction,
    Era,
    Frame,
    InjectedFault,
)

SECRET = b"sk-test-secret"
PLACEHOLDER = b"<redacted:fixture>"


def context(step_index: int = 0) -> Context:
    return Context(
        channel=Channel.TOOL,
        era=Era.MCP_2025_11_25,
        run_id="run",
        task_id="task",
        trial_index=0,
        step_index=step_index,
        virtual_time_ms=0,
    )


class IdentityRedactor:
    def redact_frame(self, frame: Frame) -> Frame:
        return frame


class TokenRedactor:
    """Replaces SECRET with PLACEHOLDER; returns the same frame when nothing matches.

    This is the redactor the pipeline conformance fixtures assume.
    """

    def redact_frame(self, frame: Frame) -> Frame:
        if SECRET not in frame.body:
            return frame
        body = frame.body.replace(SECRET, PLACEHOLDER)
        return Frame(
            channel=frame.channel,
            direction=frame.direction,
            kind=frame.kind,
            body=body,
            method=frame.method,
            status=frame.status,
            headers=frame.headers,
            faults=frame.faults,
        )


class ErrorRenderer:
    """The fixture renderer of interceptor.md section 4.2."""

    def render(self, ctx: Context, request: Frame, fault: InjectedFault) -> Frame:
        body = error_response(request.body, -32000, fault.operator)
        return make_frame(request.channel, Direction.TO_CLIENT, body)


@dataclass
class ContextRecorder:
    """A ContextFactory that records the frames it was asked about."""

    seen: list[Frame] = field(default_factory=list)

    async def __call__(self, frame: Frame) -> Context:
        self.seen.append(frame)
        return context(len(self.seen) - 1)


@dataclass
class ScriptedStage:
    """A stage whose decision and response transform are fixed; it logs every call."""

    name: str
    log: list[tuple[str, str]]
    decision: Decision = FORWARD
    transform: Callable[[Frame], Frame] | None = None
    requests: list[Frame] = field(default_factory=list)

    async def on_request(self, ctx: Context, frame: Frame) -> Decision:
        self.requests.append(frame)
        self.log.append(("request", self.name))
        return self.decision

    async def on_response(self, ctx: Context, request: Frame, response: Frame) -> Frame:
        self.requests.append(request)
        self.log.append(("response", self.name))
        return response if self.transform is None else self.transform(response)


@dataclass
class ScriptedUpstream:
    """An Upstream that returns a fixed response and records what it received."""

    response: Frame | None
    received: list[Frame] = field(default_factory=list)

    async def forward(self, ctx: Context, request: Frame) -> Frame | None:
        self.received.append(request)
        return self.response


def tool_frame(text: str | bytes, direction: Direction = Direction.TO_UPSTREAM) -> Frame:
    body = text.encode() if isinstance(text, str) else text
    return make_frame(Channel.TOOL, direction, body)


@pytest.fixture(scope="session")
def kit() -> SimpleNamespace:
    return SimpleNamespace(
        SECRET=SECRET,
        PLACEHOLDER=PLACEHOLDER,
        context=context,
        IdentityRedactor=IdentityRedactor,
        TokenRedactor=TokenRedactor,
        ErrorRenderer=ErrorRenderer,
        ContextRecorder=ContextRecorder,
        ScriptedStage=ScriptedStage,
        ScriptedUpstream=ScriptedUpstream,
        tool_frame=tool_frame,
    )
