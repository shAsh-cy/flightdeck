"""What the rows of a mutant run depend on, as one hash (docs/ADR/0018-mutant-result-reuse.md).

A row is a measurement of the code, the changes, the recorded baseline and the gate's
parameters. The key covers all of them by content: relative paths and file bytes, never
modification times or absolute paths, so the same tree has the same key in any checkout.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from flightdeck.canonical.hashing import hash_value, sha256_hex
from flightdeck.gate.errors import MutantsFileError
from flightdeck.gate.mutants import Change

_CACHE: Final = "__pycache__"


@dataclass(frozen=True, slots=True)
class Tree:
    """The files under ``root`` that match ``pattern``, except those in the top-level
    folders named in ``exclude``."""

    root: Path
    exclude: frozenset[str] = frozenset()
    pattern: str = "**/*"


@dataclass(frozen=True, slots=True, kw_only=True)
class SuiteInputs:
    """Everything a mutant run reads, by name. Names are part of the key; locations are not."""

    trees: Mapping[str, Tree]
    files: Mapping[str, Path]
    """Single files. One that does not exist counts as absent."""
    settings: Mapping[str, object]
    """JSON values: the gate's parameters and the provider settings that shape responses."""


def content_key(inputs: SuiteInputs, changes: Iterable[Change]) -> str:
    """The key of a run of ``changes`` on ``inputs``."""
    return hash_value(
        {
            "trees": {name: _tree(name, tree) for name, tree in inputs.trees.items()},
            "files": {name: _file(path) for name, path in inputs.files.items()},
            "settings": dict(inputs.settings),
            "changes": {change.id: _measured(change) for change in changes},
        }
    )


def _tree(name: str, tree: Tree) -> dict[str, str]:
    digests = {}
    for path in sorted(tree.root.glob(tree.pattern)):
        parts = path.relative_to(tree.root).parts
        if _CACHE in parts or parts[0] in tree.exclude or not path.is_file():
            continue
        digests["/".join(parts)] = sha256_hex(path.read_bytes())
    if not digests:
        raise MutantsFileError(f"no {name} files under {tree.root}: a result cannot be tied to them")
    return digests


def _file(path: Path) -> str | None:
    return sha256_hex(path.read_bytes()) if path.is_file() else None


def _measured(change: Change) -> dict[str, object]:
    """The fields of ``change`` that a row measures or repeats. The miss decision and the
    note are written after the result is seen and are read again on every run."""
    return {
        "kind": change.kind.value,
        "subject": change.subject,
        "description": change.description,
        "expected_failure": change.expected_failure,
        "prediction": change.prediction,
        "tier": change.tier,
        "overrides": dict(change.overrides),
        "patch": None if change.patch is None else _file(change.patch),
    }
