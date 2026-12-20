"""Tests for the repository scripts that gate commits and public text."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


commit_msg = _load("commit_msg_check")
check_text = _load("check_text")
status_gate = _load("status_gate")
coverage_gate = _load("coverage_gate")
precommit = _load("precommit")


def test_good_commit_message_passes() -> None:
    assert commit_msg.problems("core: add frame types\n\nBecause the pipeline needs them.\n") == []


@pytest.mark.parametrize(
    ("message", "problem"),
    [
        ("core: " + "x" * 70, "subject is"),
        ("Add things", "area: imperative"),
        ("core: add things.", "area: imperative"),
        ("core: add\nbody without blank line", "blank line"),
        ("core: add\n\n" + "y" * 80, "longer than 72"),
        ("core: add\n\nCo-authored-by: Someone <a@b.c>", "banned"),
        ("core: add\n\nWritten with Claude", "banned"),
        ("core: add\n\nThis is AI-assisted", "banned"),
        ("core: add\n\nGenerated with a tool", "banned"),
        ("core: add a — dash", "em dash"),
        ("core: add ✅ check", "emoji"),
        ("", "empty"),
    ],
)
def test_bad_commit_messages_are_rejected(message: str, problem: str) -> None:
    assert any(problem in found for found in commit_msg.problems(message))


def test_comment_lines_are_ignored() -> None:
    assert commit_msg.problems("core: add frames\n# Claude would be banned but this is a comment\n") == []


def test_text_check_flags_each_problem() -> None:
    found = check_text.problems_in("a.md", "fine\nblazing fast\nan — dash\nby ChatGPT\n")
    assert len(found) == 3


def test_status_gate_replaces_the_row_for_a_gate() -> None:
    text = f"x\n{status_gate.BEGIN}\n{status_gate.HEADER}\n| check | fail | 1 | a | t |\n{status_gate.END}\n"
    out = status_gate.updated(text, "check", "| check | pass | 2 | b | t |")
    assert "| check | pass |" in out
    assert "| check | fail |" not in out


def test_coverage_gate_computes_per_package_totals() -> None:
    files = {
        "packages/core/src/a.py": {
            "summary": {"num_statements": 10, "covered_lines": 9, "num_branches": 4, "covered_branches": 3}
        },
        "subjects/src/b.py": {"summary": {"num_statements": 5, "covered_lines": 5}},
    }
    assert coverage_gate.package_totals(files, "packages/core/src/") == (10, 9, 4, 3)
    assert coverage_gate.pct(0, 0) == 100.0


def test_precommit_checks_the_staged_content_not_the_working_file() -> None:
    """The hook is given staged bytes; what the working tree holds does not matter."""
    staged = {"docs/NOTE.md": "a staged em dash \u2014 here".encode()}
    assert precommit.text_problems(list(staged), staged) == ["docs/NOTE.md:1: em dash"]


@pytest.mark.slow
@pytest.mark.parametrize("folder", ["cassettes/sim/x", "results", "site/data"])
def test_precommit_scans_staged_results_and_site_data_for_secrets(folder: str) -> None:
    from flightdeck.redaction.fixtures import KNOWN_SECRETS

    rel = f"{folder}/leak.json"
    staged = {rel: ('{"note": "' + KNOWN_SECRETS[0].secret + '"}').encode()}
    assert precommit.scan(list(staged), staged) != 0
    clean = {rel: b'{"note": "nothing to see"}'}
    assert precommit.scan(list(clean), clean) == 0
