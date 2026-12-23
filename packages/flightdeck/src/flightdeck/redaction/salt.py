"""The per-repository redaction salt.

Placeholders are HMACs keyed by this salt, so the same secret maps to the same
placeholder on every run (request keys stay stable between record and replay)
while nobody without the salt can test a guess. The salt therefore lives
outside the repository and is readable by its owner only.
"""

from __future__ import annotations

import contextlib
import os
import stat
import tempfile
from pathlib import Path
from typing import Final

from flightdeck.contracts.config import RedactionConfig
from flightdeck.redaction.errors import SaltFileError

__all__ = ["MIN_SALT_BYTES", "SALT_BYTES", "SaltStore"]

SALT_BYTES: Final[int] = 32
MIN_SALT_BYTES: Final[int] = 16
_MAX_SALT_BYTES: Final[int] = 4096
_PRIVATE_DIR: Final[int] = 0o700
_GROUP_OR_OTHER: Final[int] = 0o077
_HAS_MODES: Final[bool] = os.name == "posix"
"""Windows reports the same mode for every writable file, whoever may read it."""
_READ_FLAGS: Final[int] = (
    os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0)
)


class SaltStore:
    """Reads the salt file named in configuration, creating it on first use."""

    __slots__ = ("_path", "_repo_root")

    def __init__(self, salt_file: str, repo_root: Path) -> None:
        self._path = Path(salt_file).expanduser().absolute()
        self._repo_root = repo_root.resolve()

    @classmethod
    def from_config(cls, config: RedactionConfig, repo_root: Path) -> SaltStore:
        return cls(config.salt_file, repo_root)

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> bytes:
        """Return the salt. Creates 32 random bytes with mode 600 if the file is missing.

        Raises SaltFileError if the file is inside the repository, readable or
        writable by group or others, not a regular file, or too short.
        """
        self._refuse_inside_repository()
        if not self._path.exists():
            self._create()
        return self._read()

    def _refuse_inside_repository(self) -> None:
        for candidate in (self._path, self._path.resolve()):
            if candidate.is_relative_to(self._repo_root):
                raise SaltFileError(f"redaction salt file {candidate} is inside the repository")

    def _create(self) -> None:
        parent = self._path.parent
        parent.mkdir(mode=_PRIVATE_DIR, parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=parent, prefix=".salt-")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(os.urandom(SALT_BYTES))
                handle.flush()
                os.fsync(handle.fileno())
            # link fails if another process created the salt first; theirs wins
            # and both processes go on to read the same file.
            with contextlib.suppress(FileExistsError):
                os.link(tmp, self._path)
        finally:
            Path(tmp).unlink()

    def _read(self) -> bytes:
        # Non-blocking so a FIFO planted at the salt path is reported, not waited on.
        fd = os.open(self._path, _READ_FLAGS)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise SaltFileError(f"redaction salt {self._path} is not a regular file")
            if _HAS_MODES and info.st_mode & _GROUP_OR_OTHER:
                raise SaltFileError(
                    f"redaction salt {self._path} is accessible by group or others; run chmod 600 on it"
                )
            salt = handle.read(_MAX_SALT_BYTES)
        if len(salt) < MIN_SALT_BYTES:
            raise SaltFileError(f"redaction salt {self._path} has fewer than {MIN_SALT_BYTES} bytes")
        return salt
