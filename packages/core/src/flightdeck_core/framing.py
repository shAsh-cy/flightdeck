"""Classify MCP messages and build frames without re-encoding them.

``classify`` implements docs/contracts/interceptor.md sections 1.1 and 4.1. It
decodes a message at most once, into small Structs that name only the fields
framing needs; msgspec skips every other field without building Python objects
for it, and ``result``/``error`` are kept as raw spans. The bytes themselves are
never re-encoded: a Frame always carries exactly what was read (invariant I10).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

import msgspec

from flightdeck_core.types import Channel, Direction, Era, Frame, FrameKind, Header

__all__ = [
    "ALLOWED_HEADERS",
    "HANDSHAKE_VERSIONS",
    "FrameInfo",
    "allowed_headers",
    "classify",
    "frame_from_info",
    "http_request_frame",
    "http_response_frame",
    "make_frame",
    "request_id_of",
]

PROTOCOL_VERSION_KEY: Final = "io.modelcontextprotocol/protocolVersion"

HANDSHAKE_VERSIONS: Final[frozenset[str]] = frozenset(
    {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
)
"""Protocol versions negotiated by the stateful initialize handshake."""

ALLOWED_HEADERS: Final[frozenset[str]] = frozenset(
    {"content-type", "retry-after", "mcp-protocol-version", "mcp-method", "mcp-name", "mcp-session-id"}
)
"""The only HTTP header names a Frame may carry. Everything else, including
authorization, cookies and API key headers, is dropped."""


class FrameInfo(msgspec.Struct, frozen=True):
    """What framing can tell about one message without understanding its method."""

    kind: FrameKind
    method: str | None
    id: object
    """JSON-RPC id of requests and responses, as decoded JSON. None otherwise.
    Typed as object because msgspec cannot introspect the recursive JsonValue alias."""
    era_hint: str | None
    """"2025-11-25" for initialize, the _meta protocol version when present, else None."""
    handshake_version: str | None = None
    """params.protocolVersion of an initialize message, when it is a string."""


UNKNOWN_INFO: Final = FrameInfo(FrameKind.UNKNOWN, None, None, None)
_STATEFUL: Final = Era.MCP_2025_11_25.value
_UNSET: Final = msgspec.UNSET


class _Meta(msgspec.Struct):
    # object, not str: a malformed value must not turn a well-formed request into unknown.
    protocol_version: object = msgspec.field(default=None, name=PROTOCOL_VERSION_KEY)


class _Params(msgspec.Struct):
    meta: _Meta | None = msgspec.field(default=None, name="_meta")
    protocol_version: object = msgspec.field(default=None, name="protocolVersion")


class _Envelope(msgspec.Struct):
    # UNSET marks an absent member, which framing must tell apart from an explicit null id.
    method: object = msgspec.UNSET
    id: object = msgspec.UNSET
    result: msgspec.Raw = msgspec.Raw()
    error: msgspec.Raw = msgspec.Raw()
    params: _Params | list[object] | None = None


class _Bare(msgspec.Struct):
    """Fallback shape for objects whose params do not fit _Params (for example a string)."""

    method: object = msgspec.UNSET
    id: object = msgspec.UNSET
    result: msgspec.Raw = msgspec.Raw()
    error: msgspec.Raw = msgspec.Raw()


class _IdOnly(msgspec.Struct):
    id: object = None


_ENVELOPE: Final = msgspec.json.Decoder(_Envelope)
_BARE: Final = msgspec.json.Decoder(_Bare)
_ID_ONLY: Final = msgspec.json.Decoder(_IdOnly)


def _is_utf8(body: bytes) -> bool:
    try:
        body.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _decode_bare(body: bytes) -> _Bare | None:
    # Valid JSON whose shape surprised _Envelope (for example string params):
    # _Bare decides whether it is an object at all. Only malformed messages get here.
    try:
        return _BARE.decode(body)
    except msgspec.DecodeError:
        return None


def _decode(body: bytes) -> _Envelope | _Bare | None:
    # msgspec does not validate the UTF-8 of members it skips, but JSON text must
    # be UTF-8; isascii() settles the common case without allocating.
    if not (body.isascii() or _is_utf8(body)):
        return None
    try:
        return _ENVELOPE.decode(body)
    except msgspec.ValidationError:
        return _decode_bare(body)
    except msgspec.DecodeError:
        return None


def _method_info(env: _Envelope | _Bare, method: str) -> FrameInfo:
    message_id = env.id
    if message_id is _UNSET:
        kind, message_id = FrameKind.NOTIFICATION, None
    elif message_id is None:
        # A method with an explicit null id is neither a request (whose id is not
        # null) nor a notification (which has no id) under section 1.1.
        return UNKNOWN_INFO
    else:
        kind = FrameKind.REQUEST
    params = env.params if type(env) is _Envelope else None
    if type(params) is not _Params:
        return FrameInfo(kind, method, message_id, _STATEFUL if method == "initialize" else None)
    if method == "initialize":
        version = params.protocol_version
        return FrameInfo(kind, method, message_id, _STATEFUL, version if type(version) is str else None)
    meta = params.meta
    hint = meta.protocol_version if meta is not None else None
    return FrameInfo(kind, method, message_id, hint if type(hint) is str else None)


def classify(body: bytes) -> FrameInfo:
    """Classify one message per docs/contracts/interceptor.md section 1.1.

    Never raises: anything that is not a JSON-RPC object of a known shape is
    ``unknown``, including invalid JSON, invalid UTF-8 and batches.
    """
    env = _decode(body)
    if env is None:
        return UNKNOWN_INFO
    method = env.method
    if type(method) is str:
        return _method_info(env, method)
    if method is _UNSET and env.id is not _UNSET and (env.result or env.error):
        return FrameInfo(FrameKind.RESPONSE, None, env.id, None)
    return UNKNOWN_INFO


def request_id_of(body: bytes) -> object:
    """The ``id`` member of a JSON-RPC object, or None when absent or not decodable.

    Used where a frame's id is needed after classification; it decodes only that
    member, so it is cheaper than classify.
    """
    try:
        return _ID_ONLY.decode(body).id
    except msgspec.DecodeError:
        return None


def frame_from_info(channel: Channel, direction: Direction, body: bytes, info: FrameInfo) -> Frame:
    """Build the Frame for ``body`` from an existing classification (no decoding)."""
    return Frame(channel=channel, direction=direction, kind=info.kind, body=body, method=info.method)


def make_frame(channel: Channel, direction: Direction, body: bytes) -> Frame:
    """Classify ``body`` and wrap it in a Frame. ``body`` is kept as the same object."""
    return frame_from_info(channel, direction, body, classify(body))


def allowed_headers(headers: Iterable[tuple[str, str]]) -> tuple[Header, ...]:
    """Lower-case header names and keep only the allow-listed ones, in input order."""
    kept: list[Header] = []
    for name, value in headers:
        lowered = name.lower()
        if lowered in ALLOWED_HEADERS:
            kept.append((lowered, value))
    return tuple(kept)


def http_request_frame(
    verb: str,
    path: str,
    body: bytes,
    headers: Iterable[tuple[str, str]],
    channel: Channel = Channel.MODEL,
) -> Frame:
    """A request frame for an HTTP exchange; ``method`` is "<VERB> <path>"."""
    return Frame(
        channel=channel,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.REQUEST,
        body=body,
        method=f"{verb} {path}",
        headers=allowed_headers(headers),
    )


def http_response_frame(
    status: int,
    body: bytes,
    headers: Iterable[tuple[str, str]],
    channel: Channel = Channel.MODEL,
) -> Frame:
    """A response frame for an HTTP exchange, carrying its status."""
    return Frame(
        channel=channel,
        direction=Direction.TO_CLIENT,
        kind=FrameKind.RESPONSE,
        body=body,
        status=status,
        headers=allowed_headers(headers),
    )
