"""Replay-then-live through the real components: the subjects suite, the loop agent, the
simulated model, the cassette store and the fault stages, as cli/compose.py wires them.

The fakes in fakes.py send no MCP notifications; the real MCP client does
(``notifications/initialized``), which is what these tests need.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from flightdeck.cli import compose
from flightdeck.contracts.cassette import GENESIS_HASH, Mode, Verdict
from flightdeck.contracts.ports import CassetteRef, FinalStatusLike, Suite, TrialKey
from flightdeck.runner.harness import Harness, make_workers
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


class AfterRefund(httpx.AsyncBaseTransport):
    """The loop agent's model transport, changed once the agent has issued a refund: the
    next chat request carries a temperature, so its key misses the recording there and
    the trial branches right after the refund was replayed."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(await request.aread() or b"{}")
        calls = [
            call["function"]["name"]
            for message in body.get("messages", [])
            for call in message.get("tool_calls") or []
        ]
        if "issue_refund" in calls:
            body["temperature"] = 0.5
            headers = {k: v for k, v in request.headers.items() if k.lower() != "content-length"}
            request = httpx.Request(request.method, request.url, headers=headers, json=body)
        return await self._inner.handle_async_request(request)


class LateCandidate:
    """The configured suite, with the loop agent's model traffic passed through AfterRefund."""

    def __init__(self, inner: Suite) -> None:
        self._inner = inner

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)

    async def run_agent(
        self, agent: str, task_id: str, **kw: Any
    ) -> FinalStatusLike:  # Any: the suite's kwargs
        kw["http_transport"] = AfterRefund(kw["http_transport"])
        return await self._inner.run_agent(agent, task_id, **kw)


def table(worker: Path, name: str) -> list[tuple[object, ...]]:
    with sqlite3.connect(worker / "w0" / "refunds.sqlite") as db:
        return db.execute(f"SELECT * FROM {name} ORDER BY 1").fetchall()


@pytest.mark.slow
async def test_a_branch_continues_from_the_state_the_replayed_prefix_left(
    asm: compose.Assembly, tmp_path: Path
) -> None:
    recorded = await asm.harness.run_one(asm.factory.spec("run-1", KEY, Mode.RECORD))
    assert recorded.outcome.verdict is Verdict.PASS

    worker = tmp_path / "late"
    harness = Harness(asm.runner_for(LateCandidate(asm.suite)), make_workers(1, worker, asm.suite), 1)  # type: ignore[arg-type]
    branched = await harness.run_one(asm.factory.spec("run-2", KEY, Mode.REPLAY_THEN_LIVE))
    # The branch starts at the model call after issue_refund: that call and the rest of
    # the trial run live, the prefix (lookups and the refund) was replayed.
    assert branched.model_forwards == 2, branched
    assert branched.tool_forwards == 1, "send_email; shadow executions are not forwards"
    assert branched.outcome.checker_passed, branched.outcome
    assert branched.outcome.verdict is Verdict.PASS
    assert not branched.outcome.duplicate_side_effect
    seeded = tmp_path / "seed" / "w0" / "refunds.sqlite"
    seeded.parent.mkdir(parents=True)
    asm.suite.seed_state(KEY.task, seeded)
    before = table(seeded.parents[1], "refunds")
    assert len(table(worker, "refunds")) == len(before) + 1, "the replayed refund, run once live"
    assert len(table(worker, "emails")) == len(table(seeded.parents[1], "emails")) + 1, "the suffix's email"
    branch = asm.cassettes.reader(branch_ref(asm))
    recording = asm.cassettes.reader(asm.factory.ref(KEY)).manifest
    assert branch.manifest.final_state_digest == recording.final_state_digest
    assert [s.step for s in branch.steps()] == list(range(len(branch.steps()))), "no shadow steps"
    assert branch.manifest.parent == recorded.trajectory_hash
    whole = asm.cassettes.reader(asm.factory.ref(KEY)).steps()
    pairs = zip(branch.steps(), whole, strict=False)
    assert branch.manifest.branch_step == next(b.step for b, w in pairs if b.key != w.key)


def branch_ref(asm: compose.Assembly) -> CassetteRef:
    return asm.factory.in_corpus(branch_corpus(asm.factory.corpus, asm.factory.agent_id)).ref(KEY)


class CommittedCorpus:
    """Reads the repository's cassettes, writes anything new under ``scratch``."""

    def __init__(self, scratch: Path) -> None:
        self._committed = compose.cassette_store(REPO / "cassettes")
        self._scratch = compose.cassette_store(scratch)

    def __getattr__(self, name: str) -> object:
        return getattr(self._committed, name)

    def writer(self, ref: CassetteRef) -> object:
        return self._scratch.writer(ref)


@pytest.mark.slow
@pytest.mark.parametrize("plan", ["clean", "mixed-30"])
async def test_shadow_execution_reproduces_the_committed_corpus(
    tmp_path: Path, plan: str, caplog: pytest.LogCaptureFixture
) -> None:
    # Shadow execution runs every replayed tool request on the live server. The tool
    # servers are deterministic (I7), so each unfaulted live answer equals the recorded
    # one; a difference would be counted and logged as a shadow mismatch.
    project = tmp_path / "repo"
    project.mkdir()
    config = project / "flightdeck.toml"
    config.write_text(
        (REPO / "flightdeck.toml")
        .read_text()
        .replace('fault_plans = "faultplans"', f'fault_plans = "{REPO / "faultplans"}"')
        .replace('salt_file = "~/.config/flightdeck/redaction-salt"', f'salt_file = "{tmp_path / "salt"}"')
    )
    store = CommittedCorpus(tmp_path / "scratch")
    asm = compose.assemble(compose.Request(config_path=config, provider="simulated", workers=1), store)  # type: ignore[arg-type]
    with asm.store, caplog.at_level(logging.WARNING, logger="flightdeck.runner.shadow"):
        for task in ("refunds-01", "refunds-04", "catalog-02", "calendar-03"):
            for trial in (0, 1):
                key = TrialKey(task=task, fault_plan=plan, seed=20261219, trial=trial)
                recorded = asm.cassettes.reader(asm.factory.ref(key)).manifest
                result = await asm.harness.run_one(asm.factory.spec("run-1", key, Mode.REPLAY_THEN_LIVE))
                assert (result.tool_forwards, result.model_forwards) == (0, 0), key
                assert result.outcome == recorded.outcome, key
    assert [r.getMessage() for r in caplog.records] == []
    scratch = tmp_path / "scratch"
    assert not scratch.exists() or not any(scratch.iterdir()), "nothing branched, nothing written"


@pytest.mark.slow
async def test_a_candidate_that_stops_early_is_scored_not_given_the_recorded_outcome(
    asm: compose.Assembly, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Every request the candidate makes matches the recording, so replay-then-live never
    # goes live; but it stops at its model call limit before the recording ends. The
    # recorded pass must not be its outcome (I2): it is scored on the live state.
    recorded = await asm.harness.run_one(asm.factory.spec("run-1", KEY, Mode.RECORD))
    assert recorded.outcome.verdict is Verdict.PASS
    calls = sum(1 for s in asm.cassettes.reader(asm.factory.ref(KEY)).steps() if s.channel == "model")
    assert calls > 2, "refunds-01 needs more model calls than the candidate's limit"
    monkeypatch.setattr("flightdeck_subjects.suite.MAX_MODEL_CALLS", 2)
    stopped = await asm.harness.run_one(asm.factory.spec("run-2", KEY, Mode.REPLAY_THEN_LIVE))
    assert (stopped.model_forwards, stopped.tool_forwards, stopped.live_tokens) == (0, 0, 0)
    assert stopped.outcome.verdict is Verdict.FAIL, stopped.outcome
    assert stopped.outcome.final_status.value == "missing"
    # Its cassette holds the replayed steps it took, so a diff can show where it stopped.
    whole = asm.cassettes.reader(asm.factory.ref(KEY)).steps()
    branch = asm.cassettes.reader(branch_ref(asm))
    assert 0 < len(branch.steps()) < len(whole)
    assert [s.hash for s in branch.steps()] == [s.hash for s in whole[: len(branch.steps())]]
    assert branch.verify_chain()
    assert stopped.trajectory_hash == branch.manifest.trajectory_hash != GENESIS_HASH
    assert (branch.manifest.parent, branch.manifest.branch_step) == (recorded.trajectory_hash, None)
    assert not stopped.outcome.checker_passed
    assert stopped.trajectory_hash != recorded.trajectory_hash
