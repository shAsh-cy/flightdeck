"""Replace a generated block between two marker comments in a text document."""

from __future__ import annotations

from pathlib import Path

from flightdeck.report.errors import MarkerError


def replace_between(text: str, begin: str, end: str, block: str) -> str:
    """Put ``block`` between the lines holding ``begin`` and ``end``; everything else is kept.

    Applying it twice with the same block gives the same text.
    """
    start = text.find(begin)
    stop = text.find(end, start + len(begin)) if start >= 0 else -1
    if start < 0 or stop < 0:
        raise MarkerError(f"markers {begin} and {end} not found in order")
    head = text[: start + len(begin)]
    body = block.strip("\n")
    return f"{head}\n{body}\n{text[stop:]}" if body else f"{head}\n{text[stop:]}"


def update_file(path: Path, begin: str, end: str, block: str) -> bool:
    """Rewrite the block in ``path``. Returns whether the file changed."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise MarkerError(f"{path} does not exist") from exc
    updated = replace_between(text, begin, end, block)
    if updated == text:
        return False
    path.write_text(updated, encoding="utf-8")
    return True
