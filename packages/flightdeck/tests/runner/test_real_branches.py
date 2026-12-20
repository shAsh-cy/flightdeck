"""Replay-then-live through the real components: the subjects suite, the loop agent, the
simulated model, the cassette store and the fault stages, as cli/compose.py wires them.

The fakes in fakes.py send no MCP notifications; the real MCP client does
(``notifications/initialized``), which is what these tests need.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from flightdeck.cli import compose
from flightdeck.contracts.cassette import Mode, Verdict
from flightdeck.contracts.ports import TrialKey
from flightdeck.runner.trial import branch_corpus
from flightdeck_core.types import FrameKind

REPO = Path(__file__).resolve().parents[4]
KEY = TrialKey(task="refunds-01", fault_plan="clean", seed=20261219, trial=0)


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
    assembly = compose.assemble(compose.Request(config_path=config, provider="simulated", workers=1))
    with assembly.store:
        yield assembly


@pytest.mark.slow
async def test_an_unchanged_agent_reuses_its_recording_despite_notifications(asm: compose.Assembly) -> None:
    recorded = await asm.harness.run_one(asm.factory.spec("run-1", KEY, Mode.RECORD))
    assert recorded.outcome.verdict is Verdict.PASS
    steps = asm.cassettes.reader(asm.factory.ref(KEY)).steps()
    assert any(step.request.kind is FrameKind.NOTIFICATION for step in steps), "a real MCP notification"

    replayed = await asm.harness.run_one(asm.factory.spec("run-2", KEY, Mode.REPLAY_THEN_LIVE))
    assert replayed.outcome == recorded.outcome
    assert replayed.trajectory_hash == recorded.trajectory_hash
    assert (replayed.tool_forwards, replayed.model_forwards, replayed.live_tokens) == (0, 0, 0)
    branch = asm.factory.in_corpus(branch_corpus(asm.factory.corpus, asm.factory.agent_id)).ref(KEY)
    assert not asm.cassettes.exists(branch), "no branch was taken, so no branch cassette is written"
