"""ADR 0006: decoding frames into MCP SDK models and re-encoding them changes the bytes.

This is why Flightdeck intercepts frames as bytes instead of building on SDK
objects (or on a proxy that is built on them): what would be recorded and
forwarded would not be what was on the wire, which breaks invariant I10.
Each case is a frame as an SDK peer or another client could send it.
"""

from __future__ import annotations

import importlib
import importlib.metadata

import mcp_types
import pytest

from flightdeck_core.framing import classify
from flightdeck_core.types import FrameKind


def _sdk_round_trip(body: bytes) -> bytes:
    """What an SDK-based proxy forwards: parse as the SDK does, serialise as its stdio transports do."""
    message = mcp_types.jsonrpc_message_adapter.validate_json(body, by_name=False)
    return message.model_dump_json(by_alias=True, exclude_unset=True).encode()


def test_versions_this_record_was_verified_against() -> None:
    assert importlib.metadata.version("mcp") == "2.4.0"
    assert importlib.metadata.version("pydantic") == "2.14.4"


@pytest.mark.parametrize(
    ("captured", "reencoded"),
    [
        pytest.param(
            b'{"id":3,"jsonrpc":"2.0","method":"tools/list"}',
            b'{"jsonrpc":"2.0","id":3,"method":"tools/list"}',
            id="envelope key order",
        ),
        pytest.param(
            b'{"jsonrpc": "2.0", "id": 3, "method": "tools/list"}',
            b'{"jsonrpc":"2.0","id":3,"method":"tools/list"}',
            id="whitespace",
        ),
        pytest.param(
            b'{"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"text","text":"caf\\u00e9"}]}}',
            '{"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"text","text":"café"}]}}'.encode(),
            id="string escapes",
        ),
        pytest.param(
            b'{"jsonrpc":"2.0","id":1.0,"method":"ping"}',
            b'{"jsonrpc":"2.0","method":"ping"}',
            id="non-integer id dropped, request becomes a notification",
        ),
    ],
)
def test_sdk_round_trip_changes_bytes(captured: bytes, reencoded: bytes) -> None:
    assert _sdk_round_trip(captured) == reencoded
    assert _sdk_round_trip(captured) != captured


def test_sdk_round_trip_can_change_the_message_kind() -> None:
    captured = b'{"jsonrpc":"2.0","id":1.0,"method":"ping"}'
    assert classify(captured).kind is FrameKind.REQUEST
    assert classify(_sdk_round_trip(captured)).kind is FrameKind.NOTIFICATION


def test_typed_results_gain_defaults_when_serialised() -> None:
    result = mcp_types.CallToolResult.model_validate(
        {"content": [{"type": "text", "text": "5"}], "isError": False}
    )
    # The 2026-07-28 resultType field appears even in a result that never had it.
    assert result.model_dump_json(by_alias=True, exclude_none=True) == (
        '{"content":[{"type":"text","text":"5"}],"isError":false,"resultType":"complete"}'
    )


def test_installed_sdk_has_no_fastmcp_proxy() -> None:
    # mcp 2.x removed mcp.server.fastmcp; importing it raises with a migration message.
    with pytest.raises(ModuleNotFoundError, match="MCPServer"):
        importlib.import_module("mcp.server.fastmcp")
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("fastmcp")
