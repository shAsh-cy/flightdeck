"""Draft spool for process mode: the stdio proxy appends, the gateway's writer merges."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

from flightdeck.cassette.spool import encode_draft
from flightdeck.contracts.errors import CassetteError
from flightdeck.contracts.ports import StepDraft

__all__ = ["FileDraftSpool"]

_FLAGS: Final[int] = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_CLOEXEC", 0)
_MODE: Final[int] = 0o600


class FileDraftSpool:
    """Implements flightdeck.contracts.ports.DraftSpool over an append-only file.

    Each draft is one line written with a single append, so lines from
    concurrent writers do not interleave. A completed write is in the kernel's page
    cache: the gateway on the same machine reads it, and it survives a crash of this
    process. It is not fsynced here; ``read_spool`` does that once, when the
    trajectory is finished (docs/ADR/0017-spool-durability.md).
    """

    __slots__ = ("_path",)

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def append(self, draft: StepDraft) -> None:
        line = encode_draft(draft)
        fd = os.open(self._path, _FLAGS, _MODE)
        try:
            written = os.write(fd, line)
            if written != len(line):
                raise CassetteError(
                    f"short write to draft spool {self._path}: {written} of {len(line)} bytes"
                )
        finally:
            os.close(fd)
