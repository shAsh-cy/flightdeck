"""I1 and I2 as Hypothesis properties over whole trajectories.

The pipeline here is a small stand-in that follows docs/contracts/interceptor.md
(redact, build the Context, stages in order, upstream, on_response in reverse
for the stages that forwarded); the real one lives in flightdeck_core.

I1: replay never serves a response for a request that does not match a
recorded one exactly after normalisation, and a request that does match is
always served.
I2: recording a sequence and replaying it yields identical responses and an
identical hash chain; mutating any single request diverges at exactly that step.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from flightdeck.canonical.clock import VirtualClock
from flightdeck.canonical.json import canonical
from flightdeck.cassette import FilesystemCassetteStore, RecordStage, ReplayStage, ReplayUpstream, normalise
from flightdeck.cassette.store import FilesystemTrajectoryReader
from flightdeck.contracts.cassette import FinalStatusValue, Manifest, TrialOutcome, Verdict
from flightdeck.contracts.config import RedactionConfig
from flightdeck.contracts.errors import ReplayDivergenceError
from flightdeck.contracts.ports import CassetteRef, TrajectoryWriter
from flightdeck.redaction import Redactor
from flightdeck.redaction.fixtures import KNOWN_SECRETS
from flightdeck.session import LocalCoordinator, TrajectorySession
from flightdeck_core.jsonrpc import with_id
from flightdeck_core.types import (
    FORWARD,
    Channel,
    Context,
    ContextFactory,
    Decision,
    Direction,
    Era,
    Frame,
    FrameKind,
    Interceptor,
    Respond,
    Upstream,
)

REDACTOR = Redactor.from_config(RedactionConfig(), b"invariant-test-salt-0123456789ab")
REF = CassetteRef(corpus="sim", subject="shop", task="t01", fault_plan="clean", seed=1, trial=0)
SECRET = KNOWN_SECRETS[0].secret
FAST = settings(max_examples=15, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@pytest.fixture(autouse=True, scope="module")
def _no_fsync() -> Iterator[None]:
    """These properties are about matching and chaining, not durability; an
    fsync costs about 30 ms here and would dominate every example."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(os, "fsync", lambda fd: None)
        yield


@dataclass(frozen=True)
class Step:
    """One exchange the agent makes, before ids are assigned."""

    channel: Channel
    kind: FrameKind
    payload: str
    """Tool name, notification method or chat content."""
    arguments: tuple[tuple[str, object], ...] = ()

    def frame(self, rid: object) -> Frame:
        if self.channel is Channel.MODEL:
            body: dict[str, object] = {
                "model": "sim",
                "messages": [{"role": "user", "content": self.payload}],
            }
            method = "POST /v1/chat/completions"
        elif self.kind is FrameKind.NOTIFICATION:
            body = {"jsonrpc": "2.0", "method": self.payload, "params": dict(self.arguments)}
            method = self.payload
        else:
            params = {"name": self.payload, "arguments": dict(self.arguments)}
            body = {"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": params}
            method = "tools/call"
        return Frame(
            channel=self.channel,
            direction=Direction.TO_UPSTREAM,
            kind=self.kind,
            body=json.dumps(body).encode(),
            method=method,
        )

    def mutated(self) -> Step:
        if self.channel is Channel.MODEL:
            return Step(self.channel, self.kind, self.payload + " (changed)")
        return Step(self.channel, self.kind, self.payload, (*self.arguments, ("__mutated", True)))


values = st.integers(-3, 3) | st.sampled_from(["a", "b", SECRET])
arguments = st.lists(
    st.tuples(st.sampled_from(["x", "y", "z"]), values), max_size=2, unique_by=lambda a: a[0]
)
steps = st.one_of(
    st.builds(
        lambda n, a: Step(Channel.TOOL, FrameKind.REQUEST, n, tuple(a)),
        st.sampled_from(["get", "put"]),
        arguments,
    ),
    st.builds(
        lambda a: Step(Channel.TOOL, FrameKind.NOTIFICATION, "notifications/progress", tuple(a)), arguments
    ),
    st.builds(lambda c: Step(Channel.MODEL, FrameKind.REQUEST, c), st.sampled_from(["hi", "plan", SECRET])),
)
sequences = st.lists(steps, min_size=1, max_size=8)


class FakeUpstream:
    """Deterministic in the request sequence, like the subjects' tool servers (I7)."""

    def __init__(self) -> None:
        self.calls = 0

    async def forward(self, ctx: Context, request: Frame) -> Frame | None:
        if request.kind is FrameKind.NOTIFICATION:
            return None
        self.calls += 1
        body = json.loads(request.body)
        if request.channel is Channel.MODEL:
            reply = {
                "id": f"c{self.calls}",
                "choices": [{"message": {"content": body["messages"][0]["content"]}}],
            }
            return Frame(
                channel=Channel.MODEL,
                direction=Direction.TO_CLIENT,
                kind=FrameKind.RESPONSE,
                body=json.dumps(reply).encode(),
                status=200,
            )
        result = {"echo": body["params"], "call": self.calls}
        reply = {"jsonrpc": "2.0", "id": body["id"], "result": result}
        return Frame(
            channel=Channel.TOOL,
            direction=Direction.TO_CLIENT,
            kind=FrameKind.RESPONSE,
            body=json.dumps(reply).encode(),
            headers=(("content-type", "application/json"),),
        )


class ContextSpy:
    """A forwarding stage that remembers the last Context, so tests can look up what replay served."""

    def __init__(self) -> None:
        self.last: Context | None = None

    async def on_request(self, ctx: Context, frame: Frame) -> Decision:
        self.last = ctx
        return FORWARD

    async def on_response(self, ctx: Context, request: Frame, response: Frame) -> Frame:
        return response


class MiniPipeline:
    def __init__(self, stages: Sequence[Interceptor], upstream: Upstream) -> None:
        self._stages = stages
        self._upstream = upstream

    async def exchange(self, request: Frame, context_for: ContextFactory) -> Frame | None:
        redacted = REDACTOR.redact_frame(request)
        ctx = await context_for(redacted)
        forwarded: list[Interceptor] = []
        response: Frame | None = None
        for stage in self._stages:
            decision = await stage.on_request(ctx, redacted)
            if isinstance(decision, Respond):
                response = REDACTOR.redact_frame(decision.frame)
                break
            forwarded.append(stage)
        else:
            upstream_response = await self._upstream.forward(ctx, request)
            if upstream_response is None:
                return None
            response = REDACTOR.redact_frame(upstream_response)
        for stage in reversed(forwarded):
            response = await stage.on_response(ctx, redacted, response)
        return response


def manifest(trajectory_hash: str, count: int) -> Manifest:
    return Manifest(
        format_version=1,
        recorder_version="test",
        normalisation_rules="norm-tool-v1+norm-model-v1",
        redaction_rules="redact-v1",
        corpus="sim",
        subject="shop",
        task="t01",
        agent="loop@0",
        seed=1,
        trial=0,
        fault_plan="clean",
        fault_plan_hash="0" * 64,
        model="sim",
        provider="simulated",
        era=Era.MCP_2025_11_25,
        simulated=True,
        steps=count,
        trajectory_hash=trajectory_hash,
        final_state_digest="0" * 64,
        outcome=TrialOutcome(verdict=Verdict.PASS, checker_passed=True, final_status=FinalStatusValue.DONE),
    )


def session(stages: Sequence[Interceptor], upstream: Upstream) -> TrajectorySession:
    pipeline = MiniPipeline(stages, upstream)
    exchangers = {Channel.TOOL: pipeline, Channel.MODEL: pipeline}
    return TrajectorySession("run", "t01", 0, LocalCoordinator(VirtualClock()), exchangers)


async def run(
    trajectory: TrajectorySession, sequence: Sequence[Step], ids: Sequence[object]
) -> list[Frame | None]:
    responses = []
    for step, rid in zip(sequence, ids, strict=True):
        era = Era.OPENAI_CHAT if step.channel is Channel.MODEL else Era.MCP_2025_11_25
        responses.append(await trajectory.exchange(step.channel, era, step.frame(rid)))
    return responses


async def record(
    root: Path, sequence: Sequence[Step], ref: CassetteRef = REF
) -> tuple[FilesystemTrajectoryReader, list[Frame | None]]:
    store = FilesystemCassetteStore(root)
    writer = store.writer(ref)
    responses = await run(
        session([RecordStage(writer)], FakeUpstream()), sequence, list(range(len(sequence)))
    )
    writer.finish(manifest)
    return store.reader(ref), responses


def normalised(frame: Frame) -> bytes:
    return canonical(normalise(frame.channel, REDACTOR.redact_frame(frame)))


# ---------------------------------------------------------------- I2


async def check_i2_round_trip(sequence: list[Step]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        reader, recorded = await record(root, sequence)
        assert reader.verify_chain()
        store = FilesystemCassetteStore(root)
        writer: TrajectoryWriter = store.writer(REF.__replace__(trial=1))
        replayed = await run(
            session([RecordStage(writer), ReplayStage(reader)], ReplayUpstream()),
            sequence,
            list(range(len(sequence))),
        )
        assert replayed == recorded
        writer.finish(manifest)
        assert (
            store.reader(REF.__replace__(trial=1)).manifest.trajectory_hash == reader.manifest.trajectory_hash
        )

        other_ids = [f"r-{i}" for i in range(len(sequence))]
        renamed = await run(session([ReplayStage(reader)], ReplayUpstream()), sequence, other_ids)
        for new, old, rid in zip(renamed, recorded, other_ids, strict=True):
            if old is None or old.channel is Channel.MODEL:
                assert new == old
            else:
                assert new is not None
                assert new.body == with_id(old.body, rid)


async def check_i2_mutation(sequence: list[Step], index: int) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        reader, _ = await record(Path(tmp), sequence)
        changed = [*sequence[:index], sequence[index].mutated(), *sequence[index + 1 :]]
        with pytest.raises(ReplayDivergenceError) as info:
            await run(session([ReplayStage(reader)], ReplayUpstream()), changed, list(range(len(changed))))
        assert info.value.step_index == index


@FAST
@given(sequences)
async def test_i2_record_then_replay_is_identical(sequence: list[Step]) -> None:
    await check_i2_round_trip(sequence)


@FAST
@given(sequences, st.data())
async def test_i2_a_single_mutation_diverges_at_that_step(sequence: list[Step], data: st.DataObject) -> None:
    await check_i2_mutation(sequence, data.draw(st.integers(0, len(sequence) - 1)))


# ---------------------------------------------------------------- I1


async def check_i1(recorded_steps: list[Step], replayed_steps: list[Step]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        reader, _ = await record(Path(tmp), recorded_steps)
        available = Counter(normalised(s.frame(0)) for s in recorded_steps)
        seen: Counter[bytes] = Counter()
        spy = ContextSpy()
        trajectory = session([spy, ReplayStage(reader)], ReplayUpstream())
        for index, step in enumerate(replayed_steps):
            frame = step.frame(f"id-{index}")
            value = normalised(frame)
            occurrence = seen[value]
            seen[value] += 1
            era = Era.OPENAI_CHAT if step.channel is Channel.MODEL else Era.MCP_2025_11_25
            try:
                served = await trajectory.exchange(step.channel, era, frame)
            except ReplayDivergenceError:
                assert available[value] <= occurrence
                return
            assert available[value] > occurrence
            assert spy.last is not None
            source = reader.lookup(step.channel, spy.last.request_key, spy.last.occurrence)
            assert source is not None
            assert canonical(normalise(step.channel, reader.request_frame(source))) == value
            original = reader.response_frame(source)
            if original is None:
                assert served is None
            elif step.channel is Channel.TOOL:
                assert served is not None
                assert served.body == with_id(original.body, f"id-{index}")
            else:
                assert served == original


@FAST
@given(sequences, st.data())
async def test_i1_replay_serves_only_exact_matches(recorded: list[Step], data: st.DataObject) -> None:
    replayed = data.draw(st.lists(st.sampled_from(recorded) | steps, min_size=1, max_size=10))
    await check_i1(recorded, replayed)


@pytest.mark.slow
@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(sequences, st.data())
async def test_i1_and_i2_thoroughly(sequence: list[Step], data: st.DataObject) -> None:
    await check_i2_round_trip(sequence)
    await check_i2_mutation(sequence, data.draw(st.integers(0, len(sequence) - 1)))
    replayed = data.draw(st.lists(st.sampled_from(sequence) | steps, min_size=1, max_size=10))
    await check_i1(sequence, replayed)
