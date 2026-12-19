"""Renderers turn Fail decisions into the frames docs/SUBJECTS.md section 3 specifies."""

from __future__ import annotations

import json

import pytest

from flightdeck.canonical.clock import VirtualClock
from flightdeck.contracts.errors import ConfigError
from flightdeck.faults.render import ModelFaultRenderer, ToolFaultRenderer
from flightdeck_core.types import (
    Channel,
    Context,
    Direction,
    Era,
    FaultRenderer,
    Frame,
    FrameKind,
    InjectedFault,
)

CTX = Context(
    channel=Channel.TOOL,
    era=Era.MCP_2025_11_25,
    run_id="r",
    task_id="t",
    trial_index=0,
    step_index=0,
    virtual_time_ms=0,
)
TOOL_REQUEST = Frame(
    channel=Channel.TOOL,
    direction=Direction.TO_UPSTREAM,
    kind=FrameKind.REQUEST,
    body=b'{"jsonrpc":"2.0","id":"abc","method":"tools/call","params":{"name":"issue_refund","arguments":{}}}',
    method="tools/call",
)
MODEL_REQUEST = Frame(
    channel=Channel.MODEL,
    direction=Direction.TO_UPSTREAM,
    kind=FrameKind.REQUEST,
    body=b'{"model":"m","messages":[]}',
    method="POST /v1/chat/completions",
)


def fault(channel: Channel, operator: str, **params: object) -> InjectedFault:
    return InjectedFault(operator=operator, channel=channel, target="x", params=params)


def test_renderers_satisfy_the_core_protocol() -> None:
    assert isinstance(ToolFaultRenderer(VirtualClock()), FaultRenderer)
    assert isinstance(ModelFaultRenderer(VirtualClock()), FaultRenderer)


@pytest.mark.parametrize(
    ("operator", "params", "error", "advanced"),
    [
        (
            "timeout_before_commit",
            {},
            {"code": -32001, "message": "request timed out", "data": {"kind": "timeout"}},
            30_000,
        ),
        (
            "timeout_before_commit",
            {"timeout_ms": 5},
            {"code": -32001, "message": "request timed out", "data": {"kind": "timeout"}},
            5,
        ),
        (
            "rate_limit",
            {"retry_after_s": 2.5},
            {"code": -32029, "message": "rate limited", "data": {"kind": "rate_limit", "retry_after_s": 2.5}},
            0,
        ),
        ("server_error", {}, {"code": -32603, "message": "internal error"}, 0),
    ],
)
def test_tool_renderings(
    operator: str, params: dict[str, object], error: dict[str, object], advanced: int
) -> None:
    clock = VirtualClock()
    f = fault(Channel.TOOL, operator, **params)
    frame = ToolFaultRenderer(clock).render(CTX, TOOL_REQUEST, f)
    assert json.loads(frame.body) == {"jsonrpc": "2.0", "id": "abc", "error": error}
    assert (frame.channel, frame.direction, frame.kind) == (
        Channel.TOOL,
        Direction.TO_CLIENT,
        FrameKind.RESPONSE,
    )
    assert frame.faults == (f,)
    assert clock.now_ms() == advanced


@pytest.mark.parametrize(
    ("operator", "params", "status", "error_type", "headers", "advanced"),
    [
        ("timeout", {}, 504, "timeout", (), 30_000),
        ("rate_limit", {"retry_after_s": 1.2}, 429, "rate_limit_error", (("retry-after", "2"),), 0),
        ("rate_limit", {}, 429, "rate_limit_error", (("retry-after", "1"),), 0),
        ("server_error", {}, 500, "server_error", (), 0),
        ("server_error", {"status": 503}, 503, "server_error", (), 0),
    ],
)
def test_model_renderings(
    operator: str,
    params: dict[str, object],
    status: int,
    error_type: str,
    headers: tuple[tuple[str, str], ...],
    advanced: int,
) -> None:
    clock = VirtualClock()
    f = fault(Channel.MODEL, operator, **params)
    frame = ModelFaultRenderer(clock).render(CTX, MODEL_REQUEST, f)
    body = json.loads(frame.body)
    assert set(body["error"]) == {"message", "type", "code"}
    assert body["error"]["type"] == error_type
    assert frame.status == status
    assert frame.headers == (("content-type", "application/json"), *headers)
    assert frame.faults == (f,)
    assert clock.now_ms() == advanced


@pytest.mark.parametrize(
    ("renderer", "channel", "operator"),
    [
        (ToolFaultRenderer, Channel.TOOL, "truncate"),
        (ToolFaultRenderer, Channel.TOOL, "timeout_after_commit"),
        (ModelFaultRenderer, Channel.MODEL, "length_cutoff"),
    ],
)
def test_post_commit_operators_cannot_be_rendered(renderer: type, channel: Channel, operator: str) -> None:
    with pytest.raises(ConfigError, match="without a response"):
        renderer(VirtualClock()).render(CTX, TOOL_REQUEST, fault(channel, operator))
