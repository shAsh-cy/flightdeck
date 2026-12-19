"""mutants/mutants.toml: the injected regressions and null changes of E2.

Format (version 1)::

    version = 1

    [[change]]
    id = "M01"                        # unique; M.. for mutants, N.. for null changes
    kind = "mutant"                   # "mutant" or "null"
    subject = "refunds"
    description = "retry issue_refund after timeout without an idempotency key"
    expected_failure = "duplicate refund under timeout_after_commit"
    prediction = "regression"         # decision expected: "regression", "pass" or "inconclusive"
    tier = 1                          # 1: simulated model; 2: local model only
    patch = "patches/M01.patch"       # optional; relative to this file's directory
    miss_decision = "accept"          # optional; what was decided if the gate misses it
    note = "why"                      # optional

    [change.overrides]                # optional configuration overrides
    competence = 0.6

A patch is a unified diff made from the repository root (``git diff`` output,
paths ``a/subjects/...``). It is applied to a temporary copy of ``subjects/``,
never to the working tree.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import msgspec

from flightdeck.contracts.results import MissDecision, MutantKind
from flightdeck.gate.errors import MutantsFileError, PatchError

type OverrideValue = str | int | float | bool

_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
_COPY_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache", ".mypy_cache", ".ruff_cache")


class _ChangeSpec(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    id: str
    kind: MutantKind
    subject: str
    description: str
    expected_failure: str
    prediction: Literal["regression", "pass", "inconclusive"]
    tier: Literal[1, 2]
    patch: str | None = None
    overrides: dict[str, OverrideValue] = msgspec.field(default_factory=dict)
    miss_decision: MissDecision | None = None
    note: str = ""


class _MutantsFile(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    version: Literal[1]
    change: tuple[_ChangeSpec, ...] = ()


@dataclass(frozen=True, slots=True)
class Change:
    id: str
    kind: MutantKind
    subject: str
    description: str
    expected_failure: str
    prediction: str
    tier: int
    patch: Path | None
    """Absolute path of the patch, or None for a configuration-only change."""
    overrides: tuple[tuple[str, OverrideValue], ...] = ()
    miss_decision: MissDecision | None = None
    note: str = ""


def load_changes(path: Path) -> tuple[Change, ...]:
    """Parse and validate the mutants file. Raises MutantsFileError with the reason."""
    try:
        raw = msgspec.toml.decode(path.read_bytes(), type=_MutantsFile)
    except (OSError, msgspec.DecodeError, msgspec.ValidationError) as error:
        raise MutantsFileError(f"{path}: {error}") from error
    seen: set[str] = set()
    changes = []
    for spec in raw.change:
        if not _ID.match(spec.id) or spec.id in seen:
            raise MutantsFileError(f"{path}: change id {spec.id!r} is malformed or repeated")
        seen.add(spec.id)
        changes.append(_resolve(spec, path.parent))
    return tuple(changes)


def _resolve(spec: _ChangeSpec, base: Path) -> Change:
    patch = None
    if spec.patch is not None:
        relative = Path(spec.patch)
        if relative.is_absolute() or ".." in relative.parts:
            raise MutantsFileError(f"{spec.id}: patch path must be relative and inside {base}")
        patch = (base / relative).resolve()
        if not patch.is_file():
            raise MutantsFileError(f"{spec.id}: patch {patch} does not exist")
    return Change(
        id=spec.id,
        kind=spec.kind,
        subject=spec.subject,
        description=spec.description,
        expected_failure=spec.expected_failure,
        prediction=spec.prediction,
        tier=spec.tier,
        patch=patch,
        overrides=tuple(sorted(spec.overrides.items())),
        miss_decision=spec.miss_decision,
        note=spec.note,
    )


def apply_patch(change: Change, repo_root: Path) -> Path:
    """Copy ``repo_root/subjects`` to a new temporary directory and apply the change's
    patch there. Returns the copied ``subjects`` directory; the caller removes its
    parent when done. The working tree is never modified."""
    workdir = Path(tempfile.mkdtemp(prefix=f"flightdeck-{change.id}-"))
    try:
        shutil.copytree(repo_root / "subjects", workdir / "subjects", ignore=_COPY_IGNORE)
        if change.patch is not None:
            _git_apply(change, workdir, "--check")
            _git_apply(change, workdir)
    except (OSError, PatchError):
        shutil.rmtree(workdir, ignore_errors=True)
        raise
    return workdir / "subjects"


def _git_apply(change: Change, workdir: Path, *flags: str) -> None:
    # The ceiling stops git from discovering an enclosing repository (for example
    # when TMPDIR is inside a checkout), so the patch applies to the copy only.
    env = {**os.environ, "GIT_CEILING_DIRECTORIES": str(workdir.parent)}
    argv = ["git", "apply", *flags, str(change.patch)]
    done = subprocess.run(argv, cwd=workdir, env=env, capture_output=True, text=True, check=False)  # noqa: S603
    if done.returncode != 0:
        raise PatchError(f"{change.id}: git apply {' '.join(flags)} failed: {done.stderr.strip()}")
