"""Shadow execution of the replayed prefix (runner.shadow): which served steps reach the
live tool server, and what is counted."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from fakes import SECRET, FakeRedactor
from test_trial import Rig, spec

from flightdeck.canonical.clock import VirtualClock
from flightdeck.contracts.cassette import Body, Message, Mode, StepRecord
from flightdeck.contracts.faultplan import FaultPlan
from flightdeck.faults.schedule import SeededSchedule
from flightdeck.faults.stage import FaultStage
from flightdeck.runner.observe import TrialIncidents
from flightdeck.runner.shadow import ShadowedCassette
from flightdeck_core.types import (
    FORWARD,
    Channel,
    Context,
    Decision,
    Direction,
    Era,
    Frame,
    FrameKind,
    InjectedFault,
    Respond,
)


def frame(kind: FrameKind, body: dict[str, object], direction: Direction = Direction.TO_UPSTREAM) -> Frame:
    method = body.get("method")
    return Frame(
        channel=Channel.TOOL,
        direction=direction,
        kind=kind,
        body=json.dumps(body).encode(),
        method=method if isinstance(method, str) else None,
    )


CALL = frame(
    FrameKind.REQUEST, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "bump"}}
)
RECORDED = frame(FrameKind.RESPONSE, {"jsonrpc": "2.0", "id": 3, "result": {"n": 1}}, Direction.TO_CLIENT)
CTX = Context(
    channel=Channel.TOOL,
    era=Era.MCP_2025_11_25,
    run_id="r",
    task_id="t",
    trial_index=0,
    step_index=4,
    virtual_time_ms=0,
    request_key="k",
    occurrence=0,
)


def record(*faults: InjectedFault) -> StepRecord:
    message = Message(kind=FrameKind.REQUEST, body=Body(size=len(CALL.body), text=CALL.body.decode()))
    return StepRecord(
        step=4,
        channel=Channel.TOOL,
        era=Era.MCP_2025_11_25,
        key="k",
        occurrence=0,
        vt_ms=0,
        request=message,
        prev="0" * 64,
        hash="1" * 64,
        faults=faults,
    )


def fault(operator: str) -> InjectedFault:
    return InjectedFault(operator=operator, channel=Channel.TOOL, target="bump")


@dataclass
class Served:
    """A cassette stage that serves ``response`` for every request and forwards the rest."""

    response: Frame = RECORDED

    async def on_request(self, ctx: Context, frame: Frame) -> Decision:
        return Respond(self.response) if frame.kind is FrameKind.REQUEST else FORWARD

    async def on_response(self, ctx: Context, request: Frame, response: Frame) -> Frame:
        return response


@dataclass
class OneStep:
    step: StepRecord

    def lookup(self, channel: Channel, key: str, occurrence: int) -> StepRecord | None:
        return self.step if (key, occurrence) == (self.step.key, self.step.occurrence) else None


@dataclass
class LiveServer:
    answer: Frame = RECORDED
    seen: list[Frame] = field(default_factory=list)

    async def forward(self, ctx: Context, request: Frame) -> Frame | None:
        self.seen.append(request)
        return self.answer


def shadowed(
    step: StepRecord, server: LiveServer, incidents: TrialIncidents, served: Served | None = None
) -> ShadowedCassette:
    schedule = SeededSchedule(FaultPlan(id="none"), "0" * 64, seed=1, subject="s", task="t", trial=0)
    faults = FaultStage(schedule, VirtualClock(), Channel.TOOL, {"bump"})
    return ShadowedCassette(served or Served(), OneStep(step), server, faults, FakeRedactor(), incidents)  # type: ignore[arg-type]


async def test_a_served_step_without_faults_runs_on_the_live_server_and_matches() -> None:
    server, incidents = LiveServer(), TrialIncidents()
    decision = await shadowed(record(), server, incidents).on_request(CTX, CALL)
    assert decision == Respond(RECORDED), "the agent still gets the recorded response"
    assert server.seen == [CALL]
    assert incidents.shadow_mismatches == 0


async def test_a_pre_commit_fault_on_the_recorded_step_is_not_shadowed() -> None:
    # The recording never reached the server: timeout_before_commit, rate_limit and
    # server_error answered in its place (docs/FAULTS.md, "pre").
    for operator in ("timeout_before_commit", "rate_limit", "server_error"):
        server = LiveServer()
        await shadowed(record(fault(operator)), server, TrialIncidents()).on_request(CTX, CALL)
        assert server.seen == [], operator


async def test_a_post_commit_fault_on_the_recorded_step_is_shadowed_without_comparing() -> None:
    # The server executed these when recorded; the recorded response was then changed.
    for operator in ("timeout_after_commit", "malformed", "truncate", "stale_read", "latency"):
        server, incidents = LiveServer(answer=CALL), TrialIncidents()
        await shadowed(record(fault(operator)), server, incidents).on_request(CTX, CALL)
        assert server.seen == [CALL], operator
        assert incidents.shadow_mismatches == 0, operator


async def test_a_different_live_answer_is_counted_not_fatal() -> None:
    other = frame(FrameKind.RESPONSE, {"jsonrpc": "2.0", "id": 3, "result": {"n": 2}}, Direction.TO_CLIENT)
    server, incidents = LiveServer(answer=other), TrialIncidents()
    decision = await shadowed(record(), server, incidents).on_request(CTX, CALL)
    assert decision == Respond(RECORDED)
    assert incidents.shadow_mismatches == 1


async def test_the_live_answer_is_compared_after_redaction() -> None:
    secret = frame(
        FrameKind.RESPONSE, {"jsonrpc": "2.0", "id": 3, "result": {"n": SECRET}}, Direction.TO_CLIENT
    )
    recorded = FakeRedactor().redact_frame(secret)
    server, incidents = LiveServer(answer=secret), TrialIncidents()
    await shadowed(record(), server, incidents, Served(recorded)).on_request(CTX, CALL)
    assert incidents.shadow_mismatches == 0


async def test_notifications_pass_through_unshadowed() -> None:
    note = frame(FrameKind.NOTIFICATION, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    server = LiveServer()
    assert await shadowed(record(), server, TrialIncidents()).on_request(CTX, note) is FORWARD
    assert server.seen == [], "forwarded by the pipeline itself, not shadowed"


async def test_strict_replay_runs_nothing_on_the_tool_server(tmp_path: Path) -> None:
    # C1: strict replay is free. The fake tool server counts calls in its state file.
    rig = Rig(tmp_path)
    await rig.run(spec())
    replayed = await rig.run(spec(mode=Mode.REPLAY, run_id="run-000002"))
    assert replayed.matched
    assert json.loads(rig.worker.state_path("alpha").read_text())["count"] == 0


async def test_replay_then_live_runs_the_prefix_on_the_tool_server(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    await rig.run(spec())
    result = await rig.run(spec(mode=Mode.REPLAY_THEN_LIVE, run_id="run-000002"))
    assert result.tool_forwards == 0, "shadow executions are not forwards"
    assert json.loads(rig.worker.state_path("alpha").read_text())["count"] == 1
