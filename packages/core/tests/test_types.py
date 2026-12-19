"""Contract tests for flightdeck_core.types."""

from __future__ import annotations

import msgspec
import pytest

from flightdeck_core.types import (
    EMPTY_LABELS,
    FORWARD,
    SLOT_ORDER,
    Channel,
    Context,
    Direction,
    Era,
    Fail,
    Forward,
    Frame,
    FrameKind,
    InjectedFault,
    Respond,
)


def _ctx() -> Context:
    return Context(
        channel=Channel.TOOL,
        era=Era.MCP_2026_07_28,
        run_id="r",
        task_id="t",
        trial_index=0,
        step_index=0,
        virtual_time_ms=0,
    )


def test_labels_are_reserved_empty_and_immutable() -> None:
    ctx = _ctx()
    assert ctx.labels is EMPTY_LABELS
    assert dict(ctx.labels) == {}
    with pytest.raises(TypeError):
        ctx.labels["taint"] = "x"  # type: ignore[index]


def test_context_is_frozen() -> None:
    ctx = _ctx()
    with pytest.raises(AttributeError):
        ctx.step_index = 1  # type: ignore[misc]


def test_policy_slot_sits_between_redaction_and_cassette() -> None:
    assert SLOT_ORDER.index("redaction") < SLOT_ORDER.index("policy") < SLOT_ORDER.index("cassette")


def test_decisions_round_trip_with_tags() -> None:
    frame = Frame(channel=Channel.TOOL, direction=Direction.TO_CLIENT, kind=FrameKind.RESPONSE, body=b"{}")
    fault = InjectedFault(operator="rate_limit", channel=Channel.TOOL, target="issue_refund")
    decoder = msgspec.json.Decoder(Forward | Respond | Fail)
    for decision in (FORWARD, Respond(frame), Fail(fault)):
        assert decoder.decode(msgspec.json.encode(decision)) == decision


def test_frame_body_is_bytes_and_frame_is_frozen() -> None:
    frame = Frame(
        channel=Channel.MODEL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.REQUEST,
        body=b"x",
        method="POST /v1/chat/completions",
    )
    with pytest.raises(AttributeError):
        frame.body = b"y"  # type: ignore[misc]
    assert frame.faults == ()
