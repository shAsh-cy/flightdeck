"""EraTracker: stateful after initialize, stateless per message, 2025-11-25 by default."""

from __future__ import annotations

import json

from flightdeck_core.era import EraTracker
from flightdeck_core.framing import classify
from flightdeck_core.types import Era

META = '"_meta":{"io.modelcontextprotocol/protocolVersion":"%s"}'


def _call(version: str | None, message_id: int = 2) -> bytes:
    params = "{" + (META % version if version else "") + "}"
    return b'{"jsonrpc":"2.0","id":%d,"method":"tools/list","params":%s}' % (message_id, params.encode())


def _initialize(version: str) -> bytes:
    params = {"protocolVersion": version}
    return json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": params}).encode()


def test_initialize_with_handshake_version_settles_the_stateful_era() -> None:
    tracker = EraTracker()
    assert tracker.settled is None
    assert tracker.observe(classify(_initialize("2025-06-18"))) is Era.MCP_2025_11_25
    assert tracker.settled is Era.MCP_2025_11_25
    assert tracker.observe(classify(b'{"jsonrpc":"2.0","method":"notifications/initialized"}')) is (
        Era.MCP_2025_11_25
    )
    assert tracker.observe(classify(_call(None))) is Era.MCP_2025_11_25


def test_initialize_with_unknown_version_does_not_settle() -> None:
    tracker = EraTracker()
    assert tracker.observe(classify(_initialize("2030-01-01"))) is Era.MCP_2025_11_25
    assert tracker.settled is None


def test_stateless_messages_are_recognised_per_message() -> None:
    tracker = EraTracker()
    assert tracker.observe(classify(_call("2026-07-28"))) is Era.MCP_2026_07_28
    assert tracker.settled is None
    assert tracker.observe(classify(_call(None, 3))) is Era.MCP_2025_11_25


def test_stateless_message_in_a_stateful_session_keeps_its_own_era() -> None:
    tracker = EraTracker()
    tracker.observe(classify(_initialize("2025-11-25")))
    assert tracker.observe(classify(_call("2026-07-28"))) is Era.MCP_2026_07_28
    assert tracker.settled is Era.MCP_2025_11_25


def test_unknown_meta_version_falls_back_to_the_session_era() -> None:
    tracker = EraTracker()
    assert tracker.observe(classify(_call("2027-01-01"))) is Era.MCP_2025_11_25


def test_initialize_notification_does_not_settle() -> None:
    tracker = EraTracker()
    body = b'{"jsonrpc":"2.0","method":"initialize","params":{"protocolVersion":"2025-11-25"}}'
    assert tracker.observe(classify(body)) is Era.MCP_2025_11_25
    assert tracker.settled is None
