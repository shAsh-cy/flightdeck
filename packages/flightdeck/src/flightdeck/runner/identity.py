"""Code identity of an agent: what manifests and the run store call it."""

from __future__ import annotations

import hashlib
from pathlib import Path

from flightdeck.contracts.errors import ConfigError


def source_files(root: Path) -> list[Path]:
    """Python sources under ``root`` in a stable order, caches excluded."""
    if root.is_file():
        return [root]
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def code_identity(name: str, root: Path) -> str:
    """``<name>@<first 12 hex of sha256 over the sources>``.

    Each file contributes its path relative to ``root`` and its bytes, so renaming a
    file changes the identity as well as editing one.
    """
    files = source_files(root)
    if not files:
        raise ConfigError(f"no Python sources for agent {name!r} under {root}")
    digest = hashlib.sha256()
    base = root.parent if root.is_file() else root
    for path in files:
        digest.update(path.relative_to(base).as_posix().encode("utf-8") + b"\x00")
        digest.update(path.read_bytes() + b"\x00")
    return f"{name}@{digest.hexdigest()[:12]}"


__all__ = ["code_identity", "source_files"]
