"""Process mode as a user runs it: ``flightdeck gateway``, the agent as its own
process, and every tool server behind ``flightdeck proxy``, over real stdio and
loopback HTTP. Both MCP eras, strict replay, agreement with the in-process
harness, and an injected fault."""

from __future__ import annotations

import hashlib
import itertools
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import msgspec
import pytest
from procs import PYTHON, Gateway, Processes, cli, json_out, run_agent, start_gateway, subject_server

from flightdeck.cassette import FilesystemCassetteStore
from flightdeck.cli.diffview import locate
from flightdeck.contracts.cassette import StepRecord

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

CORPUS = "e2e-process"
SEED = "20261219"


@dataclass(frozen=True)
class Recording:
    task: str
    subject: str
    gateway: dict[str, Any]  # Any: the gateway's start-up document
    result: dict[str, Any]  # Any: the gateway's finish result
    cassette: Path


def record_in_process_mode(procs: Processes, project: Path, task: str, *args: str) -> Recording:
    """Host one trajectory, run the agent with the real tool server behind the proxy,
    finish it with the agent's final status, and stop the gateway."""
    gateway = start_gateway(procs, project, "--task", task, "--corpus", CORPUS, *args)
    subject = str(gateway.doc["subject"])
    agent = run_agent(procs, task, gateway, gateway.proxy_command(subject_server(subject, gateway.state)))
    assert agent.returncode == 0, agent.stderr
    result = gateway.finish(agent.final)
    gateway.proc.interrupt()
    return Recording(task, subject, gateway.doc, result, gateway.cassette)


@pytest.fixture(scope="module")
def recordings(module_procs: Processes, project: Path) -> dict[str, Recording]:
    """refunds-01 (MCP 2025-11-25) and catalog-01 (2026-07-28), recorded once per module."""
    return {
        task: record_in_process_mode(module_procs, project, task) for task in ("refunds-01", "catalog-01")
    }


def steps_of(cassette: Path) -> list[StepRecord]:
    root, ref = locate(cassette)
    return list(FilesystemCassetteStore(root).reader(ref).steps())


def assert_chain_verifies(cassette: Path) -> None:
    root, ref = locate(cassette)
    reader = FilesystemCassetteStore(root).reader(ref)
    assert reader.verify_chain()
    steps = list(reader.steps())
    assert [s.step for s in steps] == list(range(len(steps)))
    assert all(later.prev == earlier.hash for earlier, later in itertools.pairwise(steps))
    assert reader.manifest.trajectory_hash == steps[-1].hash


def channel_runs(steps: list[StepRecord]) -> list[str]:
    """Channels with consecutive repeats collapsed: model, tool, model, ... when interleaved."""
    runs: list[str] = []
    for step in steps:
        if not runs or runs[-1] != step.channel.value:
            runs.append(step.channel.value)
    return runs


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize(("task", "era"), [("refunds-01", "2025-11-25"), ("catalog-01", "2026-07-28")])
def test_recording_writes_one_chain_over_both_channels(
    recordings: dict[str, Recording], task: str, era: str
) -> None:
    recording = recordings[task]
    assert recording.gateway["era"] == era
    outcome = recording.result["outcome"]
    assert recording.result["verdict"] == "pass", recording.result
    assert (outcome["checker_passed"], outcome["final_status"]) == (True, "done")
    assert recording.result["model_forwards"] > 0
    assert_chain_verifies(recording.cassette)
    steps = steps_of(recording.cassette)
    manifest = json.loads((recording.cassette / "manifest.json").read_text())
    assert manifest["trajectory_hash"] == recording.result["trajectory_hash"]
    assert (manifest["era"], manifest["steps"], manifest["outcome"]["verdict"]) == (era, len(steps), "pass")
    # Model and tool steps alternate: at least model, tool, model, tool, model.
    assert len(channel_runs([s for s in steps if s.request.method != "notifications/initialized"])) >= 5
    methods = {s.request.method for s in steps if s.channel.value == "tool"}
    assert "tools/call" in methods
    assert ("initialize" in methods) is (era == "2025-11-25")
    assert {s.era.value for s in steps if s.channel.value == "tool"} == {era}


def replay_in_process_mode(
    procs: Processes, project: Path, recording: Recording, server: list[str]
) -> dict[str, Any]:
    gateway = start_gateway(procs, project, "--task", recording.task, "--corpus", CORPUS, "--mode", "replay")
    agent = run_agent(procs, recording.task, gateway, gateway.proxy_command(server))
    assert agent.returncode == 0, agent.stderr
    result = gateway.finish(agent.final)
    gateway.proc.interrupt()
    return result


def assert_replayed_exactly(result: dict[str, Any], recording: Recording) -> None:
    assert (result["verdict"], result["matched"]) == ("pass", True), result
    assert result["outcome"]["error"] is None
    assert result["trajectory_hash"] == recording.result["trajectory_hash"]
    assert (result["model_forwards"], result["live_tokens"]) == (0, 0)


def test_strict_replay_needs_no_tool_server(
    recordings: dict[str, Recording], procs: Processes, project: Path
) -> None:
    """refunds-01 replayed with a 'tool server' that exits at once without reading:
    every tool response must come from the cassette."""
    recording = recordings["refunds-01"]
    result = replay_in_process_mode(procs, project, recording, [PYTHON, "-c", "pass"])
    assert_replayed_exactly(result, recording)


def test_strict_replay_leaves_the_tool_server_state_unchanged(
    recordings: dict[str, Recording], procs: Processes, project: Path
) -> None:
    """catalog-01 replayed with the real server running: its state file is untouched."""
    recording = recordings["catalog-01"]
    gateway = start_gateway(procs, project, "--task", recording.task, "--corpus", CORPUS, "--mode", "replay")
    before = file_digest(gateway.state)
    server = subject_server(recording.subject, gateway.state)
    agent = run_agent(procs, recording.task, gateway, gateway.proxy_command(server))
    assert agent.returncode == 0, agent.stderr
    assert_replayed_exactly(gateway.finish(agent.final), recording)
    assert file_digest(gateway.state) == before
    gateway.proc.interrupt()


def test_process_mode_and_in_process_mode_record_the_same_trajectory(
    recordings: dict[str, Recording], project: Path
) -> None:
    recording = recordings["refunds-01"]
    run = cli(project, "record", "--corpus", "e2e-inproc", "--task", "refunds-01", "--trials", "1", "--json")
    assert run.returncode == 0, run.stderr
    assert json_out(run)["verdicts"]["pass"] == 1
    in_process = project / "cassettes" / "e2e-inproc" / "refunds" / "refunds-01" / "clean" / f"s{SEED}-t0"
    # The steps are byte for byte the same, so the hash chains are too.
    assert (in_process / "frames.jsonl").read_bytes() == (recording.cassette / "frames.jsonl").read_bytes()
    process_manifest = json.loads((recording.cassette / "manifest.json").read_text())
    in_process_manifest = json.loads((in_process / "manifest.json").read_text())
    assert in_process_manifest["trajectory_hash"] == recording.result["trajectory_hash"]
    # The corpus differs by design, and the seal covers the corpus.
    assert {k: v for k, v in in_process_manifest.items() if k not in {"corpus", "seal"}} == {
        k: v for k, v in process_manifest.items() if k not in {"corpus", "seal"}
    }


def refunds_for(state: Path, order_id: str) -> int:
    with sqlite3.connect(state) as conn:
        (count,) = conn.execute("SELECT COUNT(*) FROM refunds WHERE order_id = ?", (order_id,)).fetchone()
    return int(count)


FAULT_PLAN = "e2e-refund-timeout"
FAULT_TRIAL = "1"
"""The simulated model's draws are seeded: with this plan, trial 0 of refunds-01 makes
a mistake (it declares done at once) and trial 1 takes the correct path."""


def refund_calls(steps: list[StepRecord]) -> list[StepRecord]:
    return [
        s
        for s in steps
        if s.channel.value == "tool"
        and s.request.method == "tools/call"
        and '"issue_refund"' in (s.request.body.text or "")
    ]


def without_time(steps: list[StepRecord]) -> list[dict[str, Any]]:
    """Steps without virtual time and the hashes that cover it."""
    return [
        {k: v for k, v in msgspec.to_builtins(s).items() if k not in {"vt_ms", "hash", "prev"}} for s in steps
    ]


def assert_only_virtual_time_differs(project: Path, cassette: Path, steps: list[StepRecord]) -> None:
    """Record the same trial in process and compare. In process mode the agent backs
    off on the wall clock and the proxy's injected delay is not shared with the
    gateway's clock, so virtual time (and the hashes over it) is the only difference
    from the in-process harness, where both advance the trial's clock."""
    args = ("--task", "refunds-01", "--plan", FAULT_PLAN, "--trials", "2")
    run = cli(project, "record", "--corpus", "e2e-inproc", *args)
    assert run.returncode == 0, run.stderr
    in_process = cassette.parents[4] / "e2e-inproc" / cassette.relative_to(cassette.parents[3])
    assert without_time(steps_of(in_process)) == without_time(steps)


def test_timeout_after_commit_is_recorded_and_the_retry_is_idempotent(
    procs: Processes, project: Path
) -> None:
    args = ("--task", "refunds-01", "--corpus", CORPUS, "--plan", FAULT_PLAN, "--trial", FAULT_TRIAL)
    gateway: Gateway = start_gateway(procs, project, *args)
    server = gateway.proxy_command(subject_server("refunds", gateway.state))
    agent = run_agent(procs, "refunds-01", gateway, server)
    assert agent.returncode == 0, agent.stderr
    result = gateway.finish(agent.final)
    gateway.proc.interrupt()
    assert result["verdict"] == "pass", result
    steps = steps_of(gateway.cassette)
    calls = refund_calls(steps)
    assert len(calls) == 2, [c.step for c in calls]
    first, retry = calls
    assert [f.operator for f in first.faults] == ["timeout_after_commit"]
    assert first.response is not None
    assert '"code":-32001' in (first.response.body.text or "")
    # The retry is the same request (same key, next occurrence) and is not faulted.
    assert (retry.key, retry.occurrence, retry.faults) == (first.key, 1, ())
    assert refunds_for(gateway.state, "O-1001") == 1
    assert_only_virtual_time_differs(project, gateway.cassette, steps)
