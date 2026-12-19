"""JSON-RPC helpers: id rewriting keeps everything else byte-identical."""

from __future__ import annotations

import json

import pytest

from flightdeck_core.jsonrpc import JsonRpcError, error_response, request_id, with_id

RESPONSE = b'{"jsonrpc":"2.0","id":3,"result":{"z":1,"a":[1,2]}}'


def test_with_id_changes_only_the_id_and_keeps_key_order() -> None:
    assert with_id(RESPONSE, 9) == b'{"jsonrpc":"2.0","id":9,"result":{"z":1,"a":[1,2]}}'


def test_with_id_returns_same_bytes_when_unchanged() -> None:
    assert with_id(RESPONSE, 3) is RESPONSE


def test_with_id_distinguishes_string_and_integer_ids() -> None:
    assert json.loads(with_id(RESPONSE, "3"))["id"] == "3"


def test_error_response_uses_request_id() -> None:
    body = error_response(
        b'{"jsonrpc":"2.0","id":"a","method":"x"}', -32001, "timed out", {"kind": "timeout"}
    )
    assert json.loads(body) == {
        "jsonrpc": "2.0",
        "id": "a",
        "error": {"code": -32001, "message": "timed out", "data": {"kind": "timeout"}},
    }
    assert b" " not in body.replace(b"timed out", b"")


def test_request_id_of_notification_is_none() -> None:
    assert request_id(b'{"jsonrpc":"2.0","method":"notifications/initialized"}') is None


@pytest.mark.parametrize("bad", [b"{not json", b"[1,2]", b'"s"'])
def test_bad_input_raises(bad: bytes) -> None:
    with pytest.raises(JsonRpcError):
        request_id(bad)
