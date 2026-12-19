"""Fixtures for CLI tests. The project builder and the fake components live in
cli_project.py; the runner's fakes are shared from ../runner (tests are not a package)."""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

for folder in (Path(__file__).resolve().parent, Path(__file__).resolve().parent.parent / "runner"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from cli_project import Project, make_project  # noqa: E402

from flightdeck.cli.logs import FlightdeckLogHandler  # noqa: E402


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    return make_project(tmp_path, monkeypatch)


@pytest.fixture(autouse=True)
def _detach_log_handlers() -> Iterator[None]:
    yield
    root = logging.getLogger("flightdeck")
    for handler in [h for h in root.handlers if isinstance(h, FlightdeckLogHandler)]:
        root.removeHandler(handler)
        handler.close()
