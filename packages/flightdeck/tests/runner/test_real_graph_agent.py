"""The LangGraph agent through the real components, picked by name like ``loop``.

One task of each tool server is recorded with the ``graph`` agent and the simulated
model, then replayed strictly: every trajectory is matched with no model tokens and
no tool forwards, and the checker's outcome is the recorded one. Interception does not
depend on how the agent is built.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path

import pytest

from flightdeck.cli import compose
from flightdeck.contracts.cassette import Mode, Verdict
from flightdeck.contracts.ports import TrialKey
from flightdeck_core.types import Channel

REPO = Path(__file__).resolve().parents[4]
TASKS = ("refunds-01", "catalog-01", "calendar-08")


@pytest.fixture
def asm(tmp_path: Path) -> Iterator[compose.Assembly]:
    project = tmp_path / "repo"
    project.mkdir()
    text = (REPO / "flightdeck.toml").read_text()
    text = text.replace('fault_plans = "faultplans"', f'fault_plans = "{REPO / "faultplans"}"')
    text = text.replace(
        'salt_file = "~/.config/flightdeck/redaction-salt"', f'salt_file = "{tmp_path / "salt"}"'
    )
    config = project / "flightdeck.toml"
    config.write_text(text)
    request = compose.Request(config_path=config, provider="simulated", workers=len(TASKS), agent="graph")
    assembly = compose.assemble(request)
    with assembly.store:
        yield assembly


@pytest.mark.slow
async def test_graph_recordings_replay_strictly_for_free(asm: compose.Assembly) -> None:
    assert asm.factory.agent_id.startswith("graph@")
    keys = [TrialKey(task=task, fault_plan="clean", seed=20261219, trial=0) for task in TASKS]
    recorded = await asyncio.gather(
        *(asm.harness.run_one(asm.factory.spec("run-1", key, Mode.RECORD)) for key in keys)
    )
    for key, result in zip(keys, recorded, strict=True):
        assert result.outcome.verdict in {Verdict.PASS, Verdict.FAIL}, (key.task, result.outcome.error)
        reader = asm.cassettes.reader(asm.factory.ref(key))
        assert reader.manifest.agent == asm.factory.agent_id
        assert {step.channel for step in reader.steps()} == {Channel.MODEL, Channel.TOOL}

    replayed = await asyncio.gather(
        *(asm.harness.run_one(asm.factory.spec("run-2", key, Mode.REPLAY)) for key in keys)
    )
    for before, after in zip(recorded, replayed, strict=True):
        assert after.matched, after.outcome.error
        assert after.outcome == before.outcome
        assert after.trajectory_hash == before.trajectory_hash
        assert (after.model_forwards, after.tool_forwards, after.live_tokens) == (0, 0, 0)
