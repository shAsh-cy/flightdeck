"""Record and strictly replay real subject tasks through the real components.

No fakes: the configured suite, the simulated provider, the cassette store, the
fault stage and the gateway as composed by cli/compose.py. An unchanged agent must
replay with every trajectory matched, including virtual time (each trial's clock
starts at 0 and moves only with the agent's sleeps and injected delays).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from flightdeck.cli.main import main
from flightdeck.contracts.exit_codes import ExitCode

REPO = Path(__file__).resolve().parents[4]


@pytest.fixture
def real_config(tmp_path: Path) -> Path:
    project = tmp_path / "repo"
    project.mkdir()
    text = (REPO / "flightdeck.toml").read_text()
    text = text.replace('fault_plans = "faultplans"', f'fault_plans = "{REPO / "faultplans"}"')
    # The salt must live outside the repository the config sits in.
    text = text.replace(
        'salt_file = "~/.config/flightdeck/redaction-salt"', f'salt_file = "{tmp_path / "salt"}"'
    )
    config = project / "flightdeck.toml"
    config.write_text(text)
    return config


def flightdeck(config: Path, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, dict[str, object]]:
    code = main(["--config", str(config), *args, "--json"])
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def record_and_replay(config: Path, capsys: pytest.CaptureFixture[str], plan: str) -> dict[str, object]:
    code, out = flightdeck(
        config, capsys, "record", "--corpus", "sim", "--task", "refunds-01", "--plan", plan,
        "--trials", "2", "--workers", "2",
    )  # fmt: skip
    assert code == ExitCode.OK
    assert out["verdicts"]["errored"] == 0  # type: ignore[index]
    code, out = flightdeck(config, capsys, "replay", "--corpus", "sim", "--all", "--workers", "2")
    return {"code": code, **out}


@pytest.mark.slow
def test_an_unchanged_agent_replays_its_recordings_exactly(
    real_config: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = record_and_replay(real_config, capsys, "clean")
    assert out["mismatches"] == []
    assert (out["code"], out["replayed"], out["matched"]) == (ExitCode.OK, 2, 2)
    assert (out["model_tokens"], out["tool_side_effects"]) == (0, 0)


@pytest.mark.slow
def test_replay_with_injected_delays_keeps_virtual_time(
    real_config: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for plan in ("tool-timeout_before_commit-30", "tool-latency-30", "model-timeout-30"):
        out = record_and_replay(real_config, capsys, plan)
        assert out["mismatches"] == [], plan
