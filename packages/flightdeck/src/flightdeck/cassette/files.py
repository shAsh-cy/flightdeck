"""Safe file access for cassettes: atomic writes, size and depth limits, path confinement.

Cassettes arrive in pull requests, so everything read here is untrusted input
(docs/THREAT_MODEL.md): files are read without following symlinks and with a
size cap, JSON nesting is checked before decoding, and every path is confined
to the store root.
"""

from __future__ import annotations

import contextlib
import os
import re
import stat
import tempfile
from pathlib import Path
from typing import Final

from flightdeck.contracts.errors import InputLimitError

__all__ = [
    "MAX_FRAMES_BYTES",
    "MAX_JSON_DEPTH",
    "MAX_LINE_BYTES",
    "atomic_write",
    "check_depth",
    "confine",
    "read_limited",
    "safe_component",
]

MAX_FRAMES_BYTES: Final[int] = 64 * 1024 * 1024
MAX_LINE_BYTES: Final[int] = 16 * 1024 * 1024
MAX_JSON_DEPTH: Final[int] = 64

_FILE_MODE: Final[int] = 0o644
_JSON_STRING: Final[re.Pattern[bytes]] = re.compile(rb'"[^"]*(?:"|\Z)')
"""A JSON string once escapes are removed, or an unterminated one up to the end of the
input. Matching the unterminated case keeps the scan linear; without it every later
quote starts a new attempt that runs to the end. An unterminated string is invalid
JSON and the decoder rejects it afterwards."""
_OPENERS: Final[frozenset[int]] = frozenset(b"[{")
_NOT_BRACKETS: Final[bytes] = bytes(b for b in range(256) if b not in b"[]{}")
_NOFOLLOW: Final[int] = getattr(os, "O_NOFOLLOW", 0)
"""0 on Windows, where a symlink is looked for before opening instead."""
_READ_FLAGS: Final[int] = (
    os.O_RDONLY
    | _NOFOLLOW
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_CLOEXEC", 0)
    # Windows only: without it the C runtime would translate line endings.
    | getattr(os, "O_BINARY", 0)
)
_COMPONENT: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@+=-]*")


def atomic_write(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` so readers see either the old file or the new one."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fchmod(handle.fileno(), _FILE_MODE)
            os.fsync(handle.fileno())
        Path(tmp).replace(path)
    finally:
        # After a successful replace the temporary name is gone; otherwise it
        # is removed so a failed write leaves nothing behind.
        with contextlib.suppress(FileNotFoundError):
            Path(tmp).unlink()


def read_limited(path: Path, limit: int) -> bytes:
    """Read a regular file of at most ``limit`` bytes without following a symlink.

    Raises InputLimitError for symlinks, non-regular files and oversized files.
    """
    if not _NOFOLLOW and path.is_symlink():
        raise InputLimitError(f"{path} is a symlink; cassette files must be regular files")
    try:
        fd = os.open(path, _READ_FLAGS)
    except OSError as exc:
        if path.is_symlink():
            raise InputLimitError(f"{path} is a symlink; cassette files must be regular files") from exc
        raise
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise InputLimitError(f"{path} is not a regular file")
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise InputLimitError(f"{path} is larger than {limit} bytes")
    return data


def check_depth(data: bytes, limit: int = MAX_JSON_DEPTH) -> None:
    """Raise InputLimitError if JSON ``data`` nests arrays and objects deeper than ``limit``.

    Runs before decoding so a hostile file cannot exhaust the decoder's stack.
    """
    depth = 0
    # Escapes first, left to right as JSON reads them: an escaped backslash, then an
    # escaped quote. What is left of a string has no quote inside it.
    unescaped = data.replace(b"\\\\", b"").replace(b'\\"', b"")
    for byte in _JSON_STRING.sub(b"", unescaped).translate(None, _NOT_BRACKETS):
        if byte in _OPENERS:
            depth += 1
            if depth > limit:
                raise InputLimitError(f"JSON nests deeper than {limit} levels")
        else:
            depth -= 1


def safe_component(name: str) -> str:
    """A single path component from a reference: no separators, no dot names,
    nothing that could escape or hide. Raises InputLimitError otherwise."""
    if not _COMPONENT.fullmatch(name):
        raise InputLimitError(f"{name!r} is not a safe cassette path component")
    return name


def confine(root: Path, path: Path) -> Path:
    """``path`` if it stays inside ``root`` once symlinks are resolved."""
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise InputLimitError(f"{path} resolves outside the cassette root {root}")
    return path
