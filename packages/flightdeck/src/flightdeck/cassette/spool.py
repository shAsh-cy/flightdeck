"""Draft spool format: one JSON-encoded StepDraft per line.

Written by a process that does not own the trajectory writer (the stdio proxy
in process mode) and merged by the writer on finish. Frame bodies are bytes, so
msgspec writes them as base64; a body can therefore be at most about 12 MiB
before its line passes the 16 MiB line limit.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

import msgspec

from flightdeck.cassette.files import MAX_FRAMES_BYTES, MAX_LINE_BYTES, check_depth, read_limited
from flightdeck.contracts.errors import CassetteError, InputLimitError
from flightdeck.contracts.ports import StepDraft

__all__ = ["encode_draft", "read_spool"]

_ENCODER: Final = msgspec.json.Encoder()
_DECODER: Final = msgspec.json.Decoder(StepDraft)


def encode_draft(draft: StepDraft) -> bytes:
    """One spool line, newline included."""
    line = _ENCODER.encode(draft)
    if len(line) > MAX_LINE_BYTES:
        raise InputLimitError(f"step {draft.step} is larger than the {MAX_LINE_BYTES} byte spool line limit")
    return line + b"\n"


def read_spool(path: Path) -> list[StepDraft]:
    """Every draft in the spool at ``path``; none if the file does not exist (the
    other process recorded nothing). Raises CassetteError on a malformed line.

    A spool is read when its trajectory is finished, so this is where it is made
    durable: one fsync before anything is sealed from it, instead of one per step
    (docs/ADR/0017-spool-durability.md)."""
    if not path.exists():
        return []
    data = read_limited(path, MAX_FRAMES_BYTES)
    _sync(path)
    drafts = []
    for number, line in enumerate(data.split(b"\n"), start=1):
        if not line:
            continue
        if len(line) > MAX_LINE_BYTES:
            raise InputLimitError(f"{path}:{number} is longer than {MAX_LINE_BYTES} bytes")
        check_depth(line)
        try:
            drafts.append(_DECODER.decode(line))
        except msgspec.DecodeError as exc:
            raise CassetteError(f"{path}:{number} is not a step draft: {exc}") from exc
    return drafts


def _sync(path: Path) -> None:
    """Flush the file's pages to the device, whichever process wrote them."""
    # Writable, because Windows flushes only such files; Unix also refuses a symlink here.
    fd = os.open(path, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
