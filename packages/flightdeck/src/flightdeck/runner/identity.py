"""Code identity of an agent: what manifests and the run store call it."""

from __future__ import annotations

import hashlib
import itertools
from collections.abc import Iterator, Sequence
from pathlib import Path

from flightdeck.canonical.hashing import hash_value
from flightdeck.contracts.config import ProviderConfig
from flightdeck.contracts.errors import ConfigError
from flightdeck.providers.sampling import sampling_temperature


def source_files(root: Path) -> list[Path]:
    """Python sources under ``root`` in a stable order, caches excluded."""
    if root.is_file():
        return [root]
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def _entries(files: Sequence[Path], base: Path) -> Iterator[bytes]:
    for path in files:
        yield path.relative_to(base).as_posix().encode("utf-8") + b"\x00"
        yield path.read_bytes() + b"\x00"


def code_identity(name: str, root: Path, shared: Sequence[Path] = ()) -> str:
    """``<name>@<first 12 hex of sha256 over the sources>``.

    Each file under ``root`` contributes its path relative to ``root`` and its bytes,
    so renaming a file changes the identity as well as editing one. ``shared`` are
    other source roots the agent runs; their files contribute their path relative to
    the root's parent (``loop/adapter.py``), so a change there changes the identity
    too. With no ``shared`` roots the identity is what it always was.
    """
    files = source_files(root)
    if not files:
        raise ConfigError(f"no Python sources for agent {name!r} under {root}")
    digest = hashlib.sha256()
    chunks = [_entries(files, root.parent if root.is_file() else root)]
    for extra in shared:
        extra_files = source_files(extra)
        if not extra_files:
            raise ConfigError(f"no Python sources for agent {name!r} under {extra}")
        chunks.append(_entries(extra_files, extra.parent))
    for chunk in itertools.chain.from_iterable(chunks):
        digest.update(chunk)
    return f"{name}@{digest.hexdigest()[:12]}"


def provider_identity(name: str, config: ProviderConfig) -> str:
    """``<name>@<first 12 hex of a digest over the settings that shape responses>``.

    Strict replay never calls the model, so a recording only proves something about an
    agent when it was made with the same model and the same response-shaping settings.
    Limits, timeouts and keys change when and whether a response arrives, not what it
    says, and are left out.
    """
    settings: dict[str, object] = {
        "kind": config.kind,
        "model": config.model,
        "competence": config.competence if config.kind == "simulated" else None,
        "extra_body": config.extra_body,
    }
    if config.kind != "simulated":
        # Trials used to be sent with one seed and temperature 0; recordings from then
        # are repeats of one another and must not pass for samples (docs/ADR/0021).
        settings["sampling"] = {"temperature": sampling_temperature(config), "seed": "per trial"}
    return f"{name}@{hash_value(settings)[:12]}"


__all__ = ["code_identity", "provider_identity", "source_files"]
