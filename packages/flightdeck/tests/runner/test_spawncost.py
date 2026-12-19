"""The tool-server spawn-cost measurement behind ADR 0009."""

from __future__ import annotations

import json

import pytest

from flightdeck.runner import spawncost


async def test_median_runs_one_warm_up_and_the_trials() -> None:
    calls = []

    async def trial() -> None:
        calls.append(1)

    assert await spawncost.median_ms(trial, 5) >= 0
    assert len(calls) == 6


async def test_an_in_process_trial_serves_and_stops_cleanly() -> None:
    await spawncost.in_process_trial()


@pytest.mark.slow
async def test_a_subprocess_trial_starts_and_stops_a_server() -> None:
    await spawncost.subprocess_trial()


def test_main_prints_the_medians_as_json(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def fake(trials: int) -> spawncost.SpawnCost:
        return spawncost.SpawnCost(
            trials=trials, subprocess_median_ms=2.0, in_process_median_ms=1.0, python="3.13", platform="linux"
        )

    monkeypatch.setattr(spawncost, "measure", fake)
    assert spawncost.main(["--trials", "4"]) == 0
    assert json.loads(capsys.readouterr().out)["trials"] == 4
