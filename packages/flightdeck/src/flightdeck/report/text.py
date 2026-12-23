"""Plain-text summaries of recorded content.

Recorded bodies come from tools and models, so they may hold newlines, terminal
escapes or bidirectional overrides. Summaries escape every control and
direction-changing character so what a reader sees is what was recorded.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

import msgspec

SUMMARY_LIMIT: Final[int] = 160
ELLIPSIS: Final[str] = "..."
_NAMED: Final[dict[str, str]] = {"\n": "\\n", "\r": "\\r", "\t": "\\t"}
_BIDI: Final[frozenset[int]] = frozenset((*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200E, 0x200F))
_ENCODER: Final = msgspec.json.Encoder()


def _escape_char(char: str) -> str:
    named = _NAMED.get(char)
    if named is not None:
        return named
    code = ord(char)
    if code < 0x20 or 0x7F <= code <= 0x9F:
        return f"\\x{code:02x}"
    if code in _BIDI:
        return f"\\u{code:04x}"
    return char


def escape(text: str) -> str:
    return "".join(_escape_char(char) for char in text)


def shorten(text: str, limit: int = SUMMARY_LIMIT) -> str:
    """Escape control characters, then cut to ``limit`` characters with an ellipsis."""
    escaped = escape(text)
    if len(escaped) <= limit:
        return escaped
    return escaped[: limit - len(ELLIPSIS)] + ELLIPSIS


def _shared_prefix(first: str, second: str) -> int:
    pairs = enumerate(zip(first, second, strict=False))
    return next((index for index, (a, b) in pairs if a != b), min(len(first), len(second)))


def _window_start(first: str, second: str, limit: int) -> int:
    """Where both excerpts start: 0 while the first difference shows from the beginning,
    otherwise a third of a window before it."""
    longest = max(len(first), len(second))
    room = limit - 2 * len(ELLIPSIS)
    lead = room // 3
    split = _shared_prefix(first, second)
    if longest <= limit or split + lead <= room:
        return 0
    return min(split - lead, longest - room)


def _cut(text: str, start: int, limit: int) -> str:
    head = ELLIPSIS if start else ""
    rest = text[start:]
    if len(head) + len(rest) <= limit:
        return head + rest
    return head + rest[: limit - len(head) - len(ELLIPSIS)] + ELLIPSIS


def windows(first: str, second: str, limit: int = SUMMARY_LIMIT) -> tuple[str, str]:
    """Excerpts of two different texts that show where they first differ.

    The difference is found in the full texts. Both excerpts start at the same place, and
    an ellipsis marks each cut side, so two different texts never get the same excerpt."""
    a, b = escape(first), escape(second)
    start = _window_start(a, b, limit)
    return _cut(a, start, limit), _cut(b, start, limit)


def compact(value: object) -> str:
    """Compact JSON for a value, or the string itself for strings."""
    if isinstance(value, str):
        return value
    return _ENCODER.encode(value).decode("utf-8")


def format_arguments(arguments: Mapping[str, object]) -> str:
    """``name = value`` pairs in recorded order: what a person would type.

    The spaces keep a name and its value two tokens for the secret scan, which
    would otherwise judge ``key=<hex id>`` as one random-looking string."""
    return ", ".join(f"{name} = {compact(value)}" for name, value in arguments.items())


def decode_json(text: str) -> object | None:
    """Parse JSON text; None when it is not valid JSON (a malformed fault, a cut body)."""
    try:
        parsed: object = msgspec.json.decode(text)
    except msgspec.DecodeError:
        return None
    return parsed


def as_mapping(value: object) -> Mapping[str, object]:
    if isinstance(value, dict):
        return value
    return {}


def as_list(value: object) -> list[object]:
    if isinstance(value, list):
        return value
    return []
