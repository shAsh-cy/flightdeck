"""HTTP details of the model channel shared by the providers and the gateway.

The header allow-list is docs/contracts/interceptor.md section 1. It lives here,
in the lowest layer that handles HTTP, so the gateway (requests from agents) and
the providers (responses from upstream) filter with the same list.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

import msgspec

from flightdeck_core.types import Channel, Direction, Frame, FrameKind, Header

__all__ = [
    "ALLOWED_HEADERS",
    "EVENT_STREAM_HEADERS",
    "JSON_HEADERS",
    "decode_object",
    "error_body",
    "filter_headers",
    "response_frame",
]

ALLOWED_HEADERS: Final = frozenset(
    {"content-type", "retry-after", "mcp-protocol-version", "mcp-method", "mcp-name", "mcp-session-id"}
)
JSON_HEADERS: Final[tuple[Header, ...]] = (("content-type", "application/json"),)
EVENT_STREAM_HEADERS: Final[tuple[Header, ...]] = (("content-type", "text/event-stream"),)

_ENCODER: Final = msgspec.json.Encoder()
_DECODER: Final = msgspec.json.Decoder()


def filter_headers(headers: Iterable[tuple[str, str]]) -> tuple[Header, ...]:
    """Keep allow-listed headers only, with lower-case names, in their original order.

    An allow-list rather than a deny-list: a provider that invents a new
    credential header cannot leak it into a Frame.
    """
    return tuple((name.lower(), value) for name, value in headers if name.lower() in ALLOWED_HEADERS)


def decode_object(body: bytes) -> dict[str, object] | None:
    """The body as a JSON object, or None when it is not one. Bodies come from agents
    and providers, so malformed input is an answer to give back, not an error to raise."""
    try:
        value = _DECODER.decode(body)
    except msgspec.DecodeError:
        return None
    return value if isinstance(value, dict) else None


def error_body(message: str, error_type: str, code: str) -> bytes:
    """An OpenAI-style error object, which OpenAI-compatible clients know how to report."""
    return _ENCODER.encode({"error": {"message": message, "type": error_type, "code": code}})


def response_frame(status: int, body: bytes, headers: tuple[Header, ...] = JSON_HEADERS) -> Frame:
    """A model-channel HTTP response as a Frame."""
    return Frame(
        channel=Channel.MODEL,
        direction=Direction.TO_CLIENT,
        kind=FrameKind.RESPONSE,
        body=body,
        status=status,
        headers=headers,
    )
