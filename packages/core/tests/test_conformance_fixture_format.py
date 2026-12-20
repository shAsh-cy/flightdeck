"""Every conformance fixture file is well-formed per docs/contracts/interceptor.md section 4.

The semantic runner (does the pipeline do what each fixture expects) lives next
to the framing and pipeline implementations.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parents[3] / "contracts" / "fixtures"
KINDS = {"request", "response", "notification", "unknown"}


def _lines(name: str) -> list[dict[str, object]]:
    path = FIXTURES / name
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_conformance_fixtures_directory_exists() -> None:
    assert FIXTURES.is_dir()


@pytest.mark.parametrize("fixture", _lines("framing.jsonl"), ids=lambda f: str(f["name"]))
def test_conformance_framing_fixture_shape(fixture: dict[str, object]) -> None:
    assert ("input_text" in fixture) != ("input_b64" in fixture)
    expected = fixture["expected"]
    assert isinstance(expected, dict)
    assert expected["kind"] in KINDS
    assert set(expected) == {"kind", "method", "id", "era_hint"}


@pytest.mark.parametrize("fixture", _lines("sse.jsonl"), ids=lambda f: str(f["name"]))
def test_conformance_sse_fixture_shape(fixture: dict[str, object]) -> None:
    assert ("stream_text" in fixture) != ("stream_b64" in fixture)
    expected = fixture["expected"]
    assert isinstance(expected, list)
    for event in expected:
        assert set(event) == {"event", "data_text"}


def test_conformance_fixture_names_are_unique() -> None:
    for path in FIXTURES.glob("*.jsonl"):
        names = [
            json.loads(line)["name"] for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
        ]
        assert len(names) == len(set(names)), path.name
