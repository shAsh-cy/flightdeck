"""elapsed_ms must equal what the operators advance the clock by, since replay uses it."""

from __future__ import annotations

import pytest

from flightdeck.canonical.clock import VirtualClock
from flightdeck.faults.model_ops import model_operators
from flightdeck.faults.operators import Exchange
from flightdeck.faults.timing import elapsed_ms
from flightdeck.faults.tool_ops import tool_operators
from flightdeck_core.types import Channel, Direction, Frame, FrameKind, InjectedFault

REQUEST = Frame(
    channel=Channel.TOOL,
    direction=Direction.TO_UPSTREAM,
    kind=FrameKind.REQUEST,
    body=b'{"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"search_products"}}',
    method="tools/call",
)
RESPONSE = Frame(
    channel=Channel.TOOL,
    direction=Direction.TO_CLIENT,
    kind=FrameKind.RESPONSE,
    body=b'{"jsonrpc":"2.0","id":7,"result":{"content":[]}}',
)


def injected(channel: Channel, operator: str, draw: float = 0.5, **params: object) -> InjectedFault:
    return InjectedFault(operator=operator, channel=channel, target="t", params=params, draw=draw)


def test_tool_timeouts_take_their_timeout_and_the_operator_agrees() -> None:
    for operator in ("timeout_before_commit", "timeout_after_commit"):
        fault = injected(Channel.TOOL, operator, timeout_ms=1234)
        clock = VirtualClock()
        table = tool_operators(clock)
        if operator in table.fail:
            table.fail[operator].render(REQUEST, fault)
        else:
            table.respond[operator].apply(Exchange(REQUEST, RESPONSE), fault)
        assert elapsed_ms(fault) == clock.now_ms() == 1234


def test_model_timeout_takes_its_timeout_and_the_operator_agrees() -> None:
    fault = injected(Channel.MODEL, "timeout", timeout_ms=700)
    clock = VirtualClock()
    model_operators(clock).fail["timeout"].render(REQUEST, fault)
    assert elapsed_ms(fault) == clock.now_ms() == 700


@pytest.mark.parametrize("draw", [0.0, 0.25, 0.5, 0.999])
def test_latency_matches_what_the_operator_advances(draw: float) -> None:
    fault = injected(Channel.TOOL, "latency", draw=draw, min_ms=100, max_ms=2000)
    clock = VirtualClock()
    tool_operators(clock).respond["latency"].apply(Exchange(REQUEST, RESPONSE), fault)
    assert clock.now_ms() == elapsed_ms(fault)
    assert 100 <= elapsed_ms(fault) <= 2000


def test_other_operators_take_no_time() -> None:
    assert elapsed_ms(injected(Channel.TOOL, "rate_limit", retry_after_s=2)) == 0
    assert elapsed_ms(injected(Channel.MODEL, "server_error")) == 0
    assert elapsed_ms(injected(Channel.MODEL, "latency")) == 0
