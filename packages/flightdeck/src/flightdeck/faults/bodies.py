"""Byte-level helpers the operators share: decoding, re-encoding, cutting and error frames.

Bodies are decoded at most once per operator and re-encoded with msgspec, which keeps
key order and compact separators, so an edit changes only what the operator meant to.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Final

import msgspec

from flightdeck_core.jsonrpc import error_response
from flightdeck_core.types import Channel, Direction, Frame, FrameKind, Header

__all__ = [
    "JSON_HEADERS",
    "StructuredEdit",
    "cut",
    "decode_object",
    "edit_structured",
    "encode",
    "has_result",
    "http_error_frame",
    "is_json",
    "tool_error_frame",
]

_DECODER: Final = msgspec.json.Decoder()
_ENCODER: Final = msgspec.json.Encoder()
JSON_HEADERS: Final[tuple[Header, ...]] = (("content-type", "application/json"),)

type StructuredEdit = Callable[[dict[str, object]], object | None]
"""Takes a copy of structuredContent and returns its replacement, or None if the edit
does not apply."""


def decode_object(body: bytes) -> dict[str, object] | None:
    """The body as a JSON object, or None if it is anything else."""
    try:
        value = _DECODER.decode(body)
    except msgspec.DecodeError:
        return None
    return value if isinstance(value, dict) else None


def is_json(text: bytes | str) -> bool:
    try:
        _DECODER.decode(text)
    except msgspec.DecodeError:
        return False
    return True


def encode(value: object) -> bytes:
    return _ENCODER.encode(value)


def cut(body: bytes, fraction: float) -> bytes | None:
    """Keep the leading ``fraction`` of a JSON object body, which leaves invalid JSON.

    Any proper prefix of an object's text lacks its closing brace, so the result never
    parses. None if the body is not an object long enough to cut.
    """
    text = body.rstrip()
    if len(text) < 2 or not text.startswith(b"{"):
        return None
    keep = min(max(1, int(len(text) * fraction)), len(text) - 1)
    return text[:keep]


def _result(message: dict[str, object]) -> dict[str, object] | None:
    result = message.get("result")
    return result if isinstance(result, dict) else None


def _mirror_text(result: dict[str, object], old: object, new: object) -> None:
    """MCP servers repeat structuredContent as JSON in a text block; keep the two in step
    so an agent reading either sees the same fault."""
    content = result.get("content")
    if not isinstance(content, list):
        return
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str) and is_json(text) and _DECODER.decode(text) == old:
                block["text"] = encode(new).decode("utf-8")


def edit_structured(body: bytes, edit: StructuredEdit) -> bytes | None:
    """Apply ``edit`` to a JSON-RPC result's structuredContent. None if it does not apply."""
    message = decode_object(body)
    result = None if message is None else _result(message)
    if message is None or result is None:
        return None
    structured = result.get("structuredContent")
    if not isinstance(structured, dict):
        return None
    replacement = edit(_DECODER.decode(encode(structured)))
    if replacement is None:
        return None
    result["structuredContent"] = replacement
    _mirror_text(result, structured, replacement)
    return encode(message)


def has_result(body: bytes) -> bool:
    message = decode_object(body)
    return message is not None and _result(message) is not None


def tool_error_frame(request: Frame, code: int, message: str, data: object = None) -> Frame:
    """A JSON-RPC error response to ``request`` on the tool channel."""
    return Frame(
        channel=Channel.TOOL,
        direction=Direction.TO_CLIENT,
        kind=FrameKind.RESPONSE,
        body=error_response(request.body, code, message, data),
    )


def http_error_frame(
    status: int, error: Mapping[str, object], extra_headers: tuple[Header, ...] = ()
) -> Frame:
    """An OpenAI-style error response on the model channel: {"error": {...}}."""
    return Frame(
        channel=Channel.MODEL,
        direction=Direction.TO_CLIENT,
        kind=FrameKind.RESPONSE,
        body=encode({"error": dict(error)}),
        status=status,
        headers=JSON_HEADERS + extra_headers,
    )
