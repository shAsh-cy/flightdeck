"""Fixtures for the end-to-end tests: a throwaway project and process bookkeeping.

The project has its own flightdeck.toml, cassette folder, results folder,
machine-local folder and fault plans (the repository's plus the e2e ones), and a
redaction salt outside it. Nothing is written to the repository.
"""

from __future__ import annotations

import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Final

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from procs import Processes, strays  # noqa: E402

REPO: Final = HERE.parents[1]
SCRIPTS: Final = HERE / "scripts"
STRAY_GRACE_S: Final = 30.0

REFUND_TIMEOUT_PLAN: Final = """\
id = "e2e-refund-timeout"
description = "The first issue_refund call times out after the refund was committed."

[[rules]]
channel = "tool"
target = "issue_refund"
operator = "timeout_after_commit"
probability = 1.0
"""


def make_project(root: Path) -> Path:
    """A project folder with its own configuration; returns the folder."""
    project = root / "project"
    plans = project / "faultplans"
    shutil.copytree(REPO / "faultplans", plans)
    (plans / "e2e-refund-timeout.toml").write_text(REFUND_TIMEOUT_PLAN)
    text = (REPO / "flightdeck.toml").read_text()
    salt = 'salt_file = "~/.config/flightdeck/redaction-salt"'
    assert salt in text
    # The salt must live outside the project folder.
    (project / "flightdeck.toml").write_text(text.replace(salt, f'salt_file = "{root / "salt"}"'))
    return project


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_project(tmp_path_factory.mktemp("e2e"))


@pytest.fixture(scope="module")
def module_procs(project: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Processes]:
    """Processes shared by a module's fixtures; killed when the module ends."""
    procs = Processes(project, tmp_path_factory.mktemp("logs"))
    try:
        yield procs
    finally:
        procs.close()


@pytest.fixture
def procs(project: Path, tmp_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Processes]:
    """Processes for one test. After it, nothing it started may still run."""
    started = Processes(project, tmp_path / "logs")
    try:
        yield started
    finally:
        started.close()
    left = strays(tmp_path_factory.getbasetemp(), STRAY_GRACE_S)
    assert left == [], f"processes left running: {left}"


@pytest.fixture(scope="session", autouse=True)
def no_stray_processes(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """When the suite ends, no process it started is still running."""
    yield
    left = strays(tmp_path_factory.getbasetemp(), STRAY_GRACE_S)
    assert left == [], f"processes left running after the suite: {left}"
