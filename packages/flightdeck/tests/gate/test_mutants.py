"""mutants.toml loading and patch application to a copy of subjects/."""

from __future__ import annotations

from pathlib import Path

import pytest

from flightdeck.contracts.results import MissDecision, MutantKind
from flightdeck.gate.errors import MutantsFileError, PatchError
from flightdeck.gate.mutants import Change, apply_patch, load_changes

ROOT = Path(__file__).resolve().parents[4]

PATCH = """\
diff --git a/subjects/src/flightdeck_subjects/__init__.py b/subjects/src/flightdeck_subjects/__init__.py
--- a/subjects/src/flightdeck_subjects/__init__.py
+++ b/subjects/src/flightdeck_subjects/__init__.py
@@ -1 +1 @@
-MARKER = "original"
+MARKER = "broken"
"""

ENTRY = """
[[change]]
id = "{id}"
kind = "mutant"
subject = "refunds"
description = "breaks the marker"
expected_failure = "regression"
prediction = "regression"
tier = 1
"""


def fake_repo(root: Path) -> Path:
    package = root / "subjects" / "src" / "flightdeck_subjects"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text('MARKER = "original"\n')
    (package / "__pycache__").mkdir()
    (package / "__pycache__" / "junk.pyc").write_bytes(b"x")
    return root


def write_mutants(directory: Path, body: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "mutants.toml"
    path.write_text("version = 1\n" + body)
    return path


def test_the_committed_mutants_file_loads() -> None:
    assert isinstance(load_changes(ROOT / "mutants" / "mutants.toml"), tuple)


def test_full_entry_loads_with_resolved_patch(tmp_path: Path) -> None:
    (tmp_path / "patches").mkdir()
    (tmp_path / "patches" / "M01.patch").write_text(PATCH)
    body = ENTRY.format(id="M01") + 'patch = "patches/M01.patch"\nmiss_decision = "accept"\nnote = "n"\n'
    body += '\n[change.overrides]\ncompetence = 0.6\nlabel = "x"\n'
    body += ENTRY.format(id="N1").replace('kind = "mutant"', 'kind = "null"').replace("tier = 1", "tier = 2")
    (m01, n1) = load_changes(write_mutants(tmp_path, body))
    assert m01.patch == (tmp_path / "patches" / "M01.patch").resolve()
    assert m01.overrides == (("competence", 0.6), ("label", "x"))
    assert m01.miss_decision is MissDecision.ACCEPT
    assert (m01.kind, n1.kind, n1.tier, n1.patch) == (MutantKind.MUTANT, MutantKind.NULL, 2, None)


@pytest.mark.parametrize(
    "body",
    [
        ENTRY.format(id="M01") + ENTRY.format(id="M01"),
        ENTRY.format(id="has space"),
        ENTRY.format(id="M01").replace("tier = 1", "tier = 3"),
        ENTRY.format(id="M01").replace('"regression"\ntier', '"maybe"\ntier'),
        ENTRY.format(id="M01") + 'unknown = "field"\n',
        ENTRY.format(id="M01") + 'patch = "missing.patch"\n',
        ENTRY.format(id="M01") + 'patch = "../outside.patch"\n',
        ENTRY.format(id="M01") + 'patch = "/etc/passwd"\n',
        "this is not toml = = \n",
    ],
)
def test_invalid_files_are_rejected(tmp_path: Path, body: str) -> None:
    with pytest.raises(MutantsFileError):
        load_changes(write_mutants(tmp_path, body))


def test_missing_file_is_a_mutants_file_error(tmp_path: Path) -> None:
    with pytest.raises(MutantsFileError):
        load_changes(tmp_path / "absent.toml")


def _change(patch: Path | None) -> Change:
    return Change(
        id="M01",
        kind=MutantKind.MUTANT,
        subject="refunds",
        description="d",
        expected_failure="e",
        prediction="regression",
        tier=1,
        patch=patch,
    )


def test_apply_patch_changes_only_the_copy(tmp_path: Path) -> None:
    repo = fake_repo(tmp_path / "repo")
    patch = tmp_path / "M01.patch"
    patch.write_text(PATCH)
    copy = apply_patch(_change(patch), repo)
    try:
        assert (copy / "src" / "flightdeck_subjects" / "__init__.py").read_text() == 'MARKER = "broken"\n'
        assert not (copy / "src" / "flightdeck_subjects" / "__pycache__").exists()
        assert (
            repo / "subjects" / "src" / "flightdeck_subjects" / "__init__.py"
        ).read_text() == 'MARKER = "original"\n'
        assert copy.name == "subjects"
    finally:
        import shutil

        shutil.rmtree(copy.parent)


def test_a_change_without_a_patch_is_a_plain_copy(tmp_path: Path) -> None:
    copy = apply_patch(_change(None), fake_repo(tmp_path / "repo"))
    assert (copy / "src" / "flightdeck_subjects" / "__init__.py").read_text() == 'MARKER = "original"\n'


def test_a_patch_that_does_not_apply_is_refused_and_cleaned_up(tmp_path: Path) -> None:
    repo = fake_repo(tmp_path / "repo")
    (repo / "subjects" / "src" / "flightdeck_subjects" / "__init__.py").write_text('MARKER = "other"\n')
    patch = tmp_path / "M01.patch"
    patch.write_text(PATCH)
    before = set(Path(tmp_path).iterdir())
    with pytest.raises(PatchError, match="--check"):
        apply_patch(_change(patch), repo)
    assert set(Path(tmp_path).iterdir()) == before


def test_apply_patch_works_when_the_temp_dir_is_inside_a_git_checkout(tmp_path: Path, monkeypatch) -> None:
    # Without the ceiling, git apply run inside a checkout applies paths relative
    # to that checkout's top level and would skip the copy.
    import subprocess

    checkout = tmp_path / "checkout"
    checkout.mkdir()
    subprocess.run(["git", "init", "-q", str(checkout)], check=True)
    monkeypatch.setenv("TMPDIR", str(checkout))
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", None)
    repo = fake_repo(tmp_path / "repo")
    patch = tmp_path / "M01.patch"
    patch.write_text(PATCH)
    copy = apply_patch(_change(patch), repo)
    assert copy.is_relative_to(checkout)
    assert (copy / "src" / "flightdeck_subjects" / "__init__.py").read_text() == 'MARKER = "broken"\n'
