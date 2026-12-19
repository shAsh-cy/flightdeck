"""Small JSON-RPC helpers shared by replay (id rewriting) and fault rendering.

These operate on bytes and decode at most once. A response that needs a new id is
re-encoded with msgspec, which keeps key order and compact separators, so the only
change is the id.
"""

from __future__ import annotations

from typing import Final

import msgspec

__all__ = ["JsonRpcError", "error_response", "request_id", "with_id"]

_DECODER: Final = msgspec.json.Decoder()
_ENCODER: Final = msgspec.json.Encoder()


class JsonRpcError(ValueError):
    """The bytes are not a JSON-RPC object of the expected shape."""


def _object(body: bytes) -> dict[str, object]:
    try:
        value = _DECODER.decode(body)
    except msgspec.DecodeError as exc:
        raise JsonRpcError("not valid JSON") from exc
    if not isinstance(value, dict):
        raise JsonRpcError("not a JSON object")
    return value


def request_id(body: bytes) -> object:
    """The ``id`` of a request (None for notifications). Raises JsonRpcError on bad input."""
    return _object(body).get("id")


def with_id(response: bytes, new_id: object) -> bytes:
    """Return ``response`` with its ``id`` replaced. Unchanged bytes if already equal."""
    value = _object(response)
    if value.get("id") == new_id and type(value.get("id")) is type(new_id):
        return response
    value["id"] = new_id
    return _ENCODER.encode(value)


def error_response(request: bytes, code: int, message: str, data: object = None) -> bytes:
    """A compact JSON-RPC error response for ``request``'s id."""
    error: dict[str, object] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return _ENCODER.encode({"jsonrpc": "2.0", "id": request_id(request), "error": error})
