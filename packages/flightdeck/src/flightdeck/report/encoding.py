"""Deterministic JSON for every file the report writes.

Files are diffed in review and ``make regen-check`` rebuilds them, so the same
inputs must give the same bytes: sorted keys, two-space indent, a trailing
newline, and floats rounded to four decimals so that summation order or a
platform's last-bit differences never show up as a diff.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final

import msgspec

DECIMALS: Final[int] = 4


def round4(value: float) -> float:
    """Round a float for publication. ``-0.0`` becomes ``0.0`` so it prints the same."""
    rounded = round(value, DECIMALS)
    return rounded + 0.0


def _rounded(value: object) -> object:
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return round4(value)
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_rounded(item) for item in value]
    return value


def dumps(value: object) -> str:
    """Encode a contract struct (or builtins) as deterministic, indented JSON text."""
    builtins = msgspec.to_builtins(value)
    return json.dumps(_rounded(builtins), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write_json(path: Path, value: object) -> None:
    """Write ``value`` to ``path`` only if the bytes differ, creating parent directories."""
    text = dumps(value)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return
    path.write_text(text, encoding="utf-8")
