"""``flightdeck gateway --task``: hosts one process-mode trajectory with the real components.

The server is replaced by a stub that stops at once, so the command prints what a
user needs to run the agent and returns. tests/e2e serves it for real.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from flightdeck.cli import commands
from flightdeck.cli.main import main
from flightdeck.contracts.exit_codes import ExitCode

REPO = Path(__file__).resolve().parents[4]


@pytest.fixture
def real_config(tmp_path: Path) -> Path:
    project = tmp_path / "repo"
    project.mkdir()
    text = (REPO / "flightdeck.toml").read_text()
    text = text.replace('fault_plans = "faultplans"', f'fault_plans = "{REPO / "faultplans"}"')
    text = text.replace(
        'salt_file = "~/.config/flightdeck/redaction-salt"', f'salt_file = "{tmp_path / "salt"}"'
    )
    config = project / "flightdeck.toml"
    config.write_text(text)
    return config


@dataclass
class StoppedGateway:
    url: str
    task: asyncio.Future[None]


@pytest.mark.slow
def test_hosted_gateway_prints_the_hub_token_and_state(
    real_config: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    served: list[int] = []

    async def serve(app: object, port: int) -> StoppedGateway:
        served.append(port)
        done: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        done.set_result(None)
        return StoppedGateway(url="http://127.0.0.1:4567", task=done)

    monkeypatch.setattr(commands, "serve_gateway", serve)
    argv = ["--config", str(real_config), "gateway", "--task", "catalog-01", "--port", "0", "--json"]
    assert main(argv) == ExitCode.OK
    out = json.loads(capsys.readouterr().out)
    token = out["token"]
    assert served == [0]
    assert out["hub"] == "http://127.0.0.1:4567"
    assert out["model_base_url"] == f"http://127.0.0.1:4567/t/{token}/v1"
    assert (out["task"], out["subject"], out["era"], out["mode"]) == (
        "catalog-01",
        "catalog",
        "2026-07-28",
        "record",
    )
    assert Path(out["state"]).is_file()
    assert out["cassette"].endswith("process/catalog/catalog-01/clean/s20261219-t0")

    argv = ["--config", str(real_config), "gateway", "--task", "catalog-01", "--mode", "replay"]
    assert main(argv) == ExitCode.ERROR
    assert "no cassette" in capsys.readouterr().out
