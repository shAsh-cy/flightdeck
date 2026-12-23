"""The key that decides whether recorded mutant rows still hold."""

from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path

import pytest

from flightdeck.contracts.results import MissDecision, MutantKind
from flightdeck.gate.content_key import SuiteInputs, Tree, content_key
from flightdeck.gate.errors import MutantsFileError
from flightdeck.gate.mutants import Change


def make_tree(root: Path) -> Path:
    for name, text in {
        "subjects/src/pkg/agent.py": "RETRIES = 2\n",
        "subjects/src/pkg/data.json": "{}\n",
        "flightdeck/gate/tally.py": "x = 1\n",
        "flightdeck/report/text.py": "y = 1\n",
        "sim/refunds/refunds-01/clean/s1-t0/manifest.json": '{"trajectory_hash": "a"}',
        "sim/refunds/refunds-01/clean/s1-t0/frames.jsonl": "{}\n",
        "patches/M01.patch": "diff\n",
        "uv.lock": "version = 1\n",
    }.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def change(root: Path, **fields: object) -> Change:
    values: dict[str, object] = {
        "id": "M01",
        "kind": MutantKind.MUTANT,
        "subject": "refunds",
        "description": "d",
        "expected_failure": "f",
        "prediction": "regression",
        "tier": 1,
        "patch": root / "patches" / "M01.patch",
    }
    return Change(**{**values, **fields})  # type: ignore[arg-type]


def inputs(root: Path) -> SuiteInputs:
    return SuiteInputs(
        trees={
            "subjects": Tree(root / "subjects" / "src"),
            "flightdeck": Tree(root / "flightdeck", exclude=frozenset({"report"})),
            "baseline": Tree(root / "sim", pattern="**/manifest.json"),
        },
        files={"lock": root / "uv.lock"},
        settings={"alpha": 0.05, "seed": 7},
    )


def key(root: Path, **fields: object) -> str:
    return content_key(inputs(root), [change(root, **fields)])


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    return make_tree(tmp_path / "a")


@pytest.mark.parametrize(
    "name",
    [
        "subjects/src/pkg/agent.py",
        "subjects/src/pkg/data.json",
        "flightdeck/gate/tally.py",
        "sim/refunds/refunds-01/clean/s1-t0/manifest.json",
        "patches/M01.patch",
        "uv.lock",
    ],
)
def test_a_change_to_any_input_gives_another_key(tree: Path, name: str) -> None:
    before = key(tree)
    (tree / name).write_text("changed\n")
    assert key(tree) != before


def test_adding_removing_or_renaming_a_source_gives_another_key(tree: Path) -> None:
    before = key(tree)
    source = tree / "subjects" / "src" / "pkg" / "agent.py"
    renamed = source.with_name("agent2.py")
    source.rename(renamed)
    assert key(tree) != before
    renamed.rename(source)
    assert key(tree) == before
    source.with_name("new.py").write_text("")
    assert key(tree) != before


def test_what_cannot_change_a_result_keeps_the_key(tree: Path) -> None:
    before = key(tree)
    (tree / "flightdeck" / "report" / "text.py").write_text("y = 2\n")
    cache = tree / "subjects" / "src" / "pkg" / "__pycache__"
    cache.mkdir()
    (cache / "agent.cpython-313.pyc").write_bytes(b"\x00")
    (tree / "subjects" / "src" / "pkg" / "agent.py").touch()
    assert key(tree) == before


def test_a_note_or_a_miss_decision_keeps_the_key_and_a_measured_field_does_not(tree: Path) -> None:
    before = key(tree)
    assert key(tree, note="why", miss_decision=MissDecision.ACCEPT) == before
    assert key(tree, prediction="pass") != before
    assert key(tree, overrides=(("competence", 0.6),)) != before
    assert key(tree, patch=None) != before


def test_the_same_tree_has_the_same_key_in_another_directory(tree: Path, tmp_path: Path) -> None:
    copy = tmp_path / "elsewhere" / "b"
    shutil.copytree(tree, copy)
    assert key(copy) == key(tree)


def test_settings_count_and_the_order_of_changes_does_not(tree: Path) -> None:
    base = inputs(tree)
    one, two = change(tree), change(tree, id="N1", patch=None)
    assert content_key(base, [one, two]) == content_key(base, [two, one])
    other = dataclasses.replace(base, settings={"alpha": 0.01, "seed": 7})
    assert content_key(other, [one]) != content_key(base, [one])


def test_a_missing_file_is_part_of_the_key_and_an_empty_tree_is_an_error(tree: Path) -> None:
    before = key(tree)
    (tree / "uv.lock").unlink()
    assert key(tree) != before
    shutil.rmtree(tree / "sim")
    with pytest.raises(MutantsFileError, match="baseline"):
        key(tree)
