"""Printing recorded content safely. Tool output and model text are untrusted: a
terminal escape sequence or a bidirectional override in a recorded body must reach
the screen as visible text, not as an instruction to the terminal."""

from __future__ import annotations

import unicodedata
from typing import Final

_ESCAPED_CATEGORIES: Final = frozenset({"Cc", "Cf", "Zl", "Zp"})


def _escape_char(char: str) -> str:
    code = ord(char)
    if code <= 0xFF:
        return f"\\x{code:02x}"
    if code <= 0xFFFF:
        return f"\\u{code:04x}"
    return f"\\U{code:08x}"


def escape_control(text: str) -> str:
    """``text`` with every control, format and line separator character written as a
    backslash escape. Backslashes are doubled so the result is unambiguous."""
    out: list[str] = []
    for char in text:
        if char == "\\":
            out.append("\\\\")
        elif unicodedata.category(char) in _ESCAPED_CATEGORIES:
            out.append(_escape_char(char))
        else:
            out.append(char)
    return "".join(out)


__all__ = ["escape_control"]
