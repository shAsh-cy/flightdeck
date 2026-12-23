"""Cassette stages per mode: record, strict replay, replay then live, and the factory."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from flightdeck.cassette import (
    GATE_MODES,
    CassetteStages,
    FilesystemCassetteStore,
    RecordStage,
    ReplayStage,
    ReplayThenLiveStage,
    ReplayUpstream,
    key_for,
    key_of,
)
from flightdeck.cassette.divergence import MAX_FIELD_CHANGES, field_diff
from flightdeck.cassette.errors import ReplayUpstreamError, StageInputError, UnsupportedModeError
from flightdeck.cassette.stages import draft_for
from flightdeck.cassette.store import FilesystemTrajectoryReader
from flightdeck.contracts.cassette import (
    BLOB_THRESHOLD,
    FinalStatusValue,
    Manifest,
    Mode,
    TrialOutcome,
    Verdict,
)
from flightdeck.contracts.errors import CassetteError, ReplayDivergenceError
from flightdeck.contracts.ports import CassetteRef, StepDraft
from flightdeck_core.types import (
    FORWARD,
    Channel,
    Context,
    Direction,
    Era,
    Frame,
    FrameKind,
    InjectedFault,
    Respond,
)

REF = CassetteRef(corpus="sim", subject="shop", task="t01", fault_plan="clean", seed=1, trial=0)
FAULT = InjectedFault(operator="schema_drift", channel=Channel.TOOL, target="refund")


def call(rid: object, tool: str = "refund", **arguments: Any) -> Frame:
    body = {
        "jsonrpc": "2.0",
        "id": rid,
        "method": "tools/call",
        "params": {"name": tool, "arguments": arguments},
    }
    return Frame(
        channel=Channel.TOOL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.REQUEST,
        body=json.dumps(body).encode(),
        method="tools/call",
    )


def note(method: str = "notifications/initialized") -> Frame:
    body = json.dumps({"jsonrpc": "2.0", "method": method}).encode()
    return Frame(
        channel=Channel.TOOL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.NOTIFICATION,
        body=body,
        method=method,
    )


def unknown(body: bytes) -> Frame:
    return Frame(channel=Channel.TOOL, direction=Direction.TO_UPSTREAM, kind=FrameKind.UNKNOWN, body=body)


def result(rid: object, value: object, faults: tuple[InjectedFault, ...] = ()) -> Frame:
    body = json.dumps({"jsonrpc": "2.0", "id": rid, "result": value}).encode()
    return Frame(
        channel=Channel.TOOL, direction=Direction.TO_CLIENT, kind=FrameKind.RESPONSE, body=body, faults=faults
    )


def chat(content: str) -> Frame:
    body = json.dumps({"model": "sim", "messages": [{"role": "user", "content": content}]}).encode()
    return Frame(
        channel=Channel.MODEL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.REQUEST,
        body=body,
        method="POST /v1/chat/completions",
    )


def completion(text: str) -> Frame:
    body = json.dumps({"id": "chatcmpl-1", "choices": [{"message": {"content": text}}]}).encode()
    return Frame(
        channel=Channel.MODEL, direction=Direction.TO_CLIENT, kind=FrameKind.RESPONSE, body=body, status=200
    )


class Steps:
    """Hands out contexts the way the session does."""

    def __init__(self) -> None:
        self.step = 0
        self.seen: dict[tuple[Channel, str], int] = {}

    def ctx(self, frame: Frame) -> Context:
        key = key_of(frame.channel, frame)
        occurrence = self.seen.get((frame.channel, key), 0)
        self.seen[(frame.channel, key)] = occurrence + 1
        era = Era.OPENAI_CHAT if frame.channel is Channel.MODEL else Era.MCP_2025_11_25
        context = Context(
            channel=frame.channel,
            era=era,
            run_id="r",
            task_id="t01",
            trial_index=0,
            step_index=self.step,
            virtual_time_ms=self.step * 5,
            request_key=key,
            occurrence=occurrence,
        )
        self.step += 1
        return context


class ListWriter:
    def __init__(self) -> None:
        self.drafts: list[StepDraft] = []

    def append(self, draft: StepDraft) -> None:
        self.drafts.append(draft)

    def add_spool(self, path: Path) -> None:  # pragma: no cover - unused
        raise NotImplementedError

    def finish(self, build_manifest: Any) -> Path:  # pragma: no cover - unused
        raise NotImplementedError


def manifest(trajectory_hash: str, steps: int) -> Manifest:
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
        steps=steps,
        trajectory_hash=trajectory_hash,
        final_state_digest="0" * 64,
        outcome=TrialOutcome(verdict=Verdict.PASS, checker_passed=True, final_status=FinalStatusValue.DONE),
    )


async def record(
    tmp_path: Path, exchanges: Sequence[tuple[Frame, Frame | None]], ref: CassetteRef = REF
) -> FilesystemTrajectoryReader:
    store = FilesystemCassetteStore(tmp_path / "cassettes")
    writer = store.writer(ref)
    stage = RecordStage(writer)
    steps = Steps()
    for request, response in exchanges:
        ctx = steps.ctx(request)
        assert await stage.on_request(ctx, request) is FORWARD
        if response is not None:
            assert await stage.on_response(ctx, request, response) is response
    writer.finish(manifest)
    return store.reader(ref)


# ---------------------------------------------------------------- record


async def test_record_stage_writes_requests_on_the_response_path() -> None:
    writer = ListWriter()
    stage = RecordStage(writer)
    steps = Steps()
    request, response = call(1, amount=5), result(1, {"ok": True}, (FAULT,))
    ctx = steps.ctx(request)
    assert await stage.on_request(ctx, request) is FORWARD
    assert writer.drafts == []
    assert await stage.on_response(ctx, request, response) is response
    assert writer.drafts == [
        StepDraft(
            step=0,
            channel=Channel.TOOL,
            era=Era.MCP_2025_11_25,
            key=ctx.request_key,
            occurrence=0,
            vt_ms=0,
            request=request,
            response=response,
            faults=(FAULT,),
        )
    ]


async def test_record_stage_writes_notifications_and_unknown_frames_on_the_request_path() -> None:
    writer = ListWriter()
    stage = RecordStage(writer)
    steps = Steps()
    for frame in (note(), unknown(b"[1,2]")):
        ctx = steps.ctx(frame)
        assert await stage.on_request(ctx, frame) is FORWARD
        await stage.on_response(ctx, frame, result(None, {}))
    assert [(d.step, d.request.kind, d.response) for d in writer.drafts] == [
        (0, FrameKind.NOTIFICATION, None),
        (1, FrameKind.UNKNOWN, None),
    ]
    assert writer.drafts[1].key == ""


# ---------------------------------------------------------------- strict replay


async def test_replay_serves_the_recorded_response_with_the_current_id(tmp_path: Path) -> None:
    reader = await record(tmp_path, [(call(1, amount=5), result(1, {"n": 1}, (FAULT,)))])
    stage = ReplayStage(reader)
    decision = await stage.on_request(Steps().ctx(call("abc", amount=5)), call("abc", amount=5))
    assert isinstance(decision, Respond)
    assert json.loads(decision.frame.body) == {"jsonrpc": "2.0", "id": "abc", "result": {"n": 1}}
    assert decision.frame.faults == (FAULT,)
    assert decision.frame.direction is Direction.TO_CLIENT


async def test_replay_with_the_same_id_serves_the_recorded_bytes(tmp_path: Path) -> None:
    recorded = result(1, {"z": 1, "a": 2})
    reader = await record(tmp_path, [(call(1), recorded)])
    decision = await ReplayStage(reader).on_request(Steps().ctx(call(1)), call(1))
    assert isinstance(decision, Respond)
    assert decision.frame.body == recorded.body


async def test_replay_does_not_touch_model_responses(tmp_path: Path) -> None:
    recorded = completion("hi")
    reader = await record(tmp_path, [(chat("hello"), recorded)])
    decision = await ReplayStage(reader).on_request(Steps().ctx(chat("hello")), chat("hello"))
    assert isinstance(decision, Respond)
    assert decision.frame == recorded


async def test_replay_serves_unparseable_responses_unchanged(tmp_path: Path) -> None:
    truncated = Frame(
        channel=Channel.TOOL, direction=Direction.TO_CLIENT, kind=FrameKind.RESPONSE, body=b'{"jsonrp'
    )
    reader = await record(tmp_path, [(call(1), truncated)])
    decision = await ReplayStage(reader).on_request(Steps().ctx(call(9)), call(9))
    assert isinstance(decision, Respond)
    assert decision.frame.body == b'{"jsonrp'


async def test_retries_replay_their_own_occurrence(tmp_path: Path) -> None:
    reader = await record(tmp_path, [(call(1), result(1, "first")), (call(2), result(2, "second"))])
    stage, steps = ReplayStage(reader), Steps()
    bodies = []
    for rid in (7, 8):
        decision = await stage.on_request(steps.ctx(call(rid)), call(rid))
        assert isinstance(decision, Respond)
        bodies.append(json.loads(decision.frame.body)["result"])
    assert bodies == ["first", "second"]
    with pytest.raises(ReplayDivergenceError) as info:
        await stage.on_request(steps.ctx(call(9)), call(9))
    assert info.value.step_index == 2


async def test_a_miss_raises_divergence_with_a_structured_diff(tmp_path: Path) -> None:
    reader = await record(
        tmp_path,
        [
            (chat("go"), completion("call refund")),
            (call(1, amount=5), result(1, "ok")),
            (call(2, tool="lookup", order="o1"), result(2, "found")),
        ],
    )
    stage, steps = ReplayStage(reader), Steps()
    await stage.on_request(steps.ctx(chat("go")), chat("go"))
    changed = call(3, amount=6, note="x")
    with pytest.raises(ReplayDivergenceError) as info:
        await stage.on_request(steps.ctx(changed), changed)
    diff = info.value.diff
    assert info.value.step_index == 1
    assert diff["actual"] == {
        "kind": "request",
        "method": "tools/call",
        "tool": "refund",
        "request": {
            "jsonrpc": "2.0",
            "method": "tools/call",
            "params": {"name": "refund", "arguments": {"amount": 6, "note": "x"}},
        },
    }
    assert diff["recorded_at_step"]["step"] == 1  # type: ignore[index]
    assert diff["recorded_at_step"]["tool"] == "refund"  # type: ignore[index]
    assert [s["step"] for s in diff["same_target"]] == [1]  # type: ignore[union-attr]
    assert diff["compared_with_step"] == 1
    assert diff["field_diff"] == [
        {"path": "/params/arguments/amount", "change": "changed", "recorded": 5, "actual": 6},
        {"path": "/params/arguments/note", "change": "added", "actual": "x"},
    ]
    json.dumps(diff)


async def test_diff_compares_with_the_same_tool_when_the_step_moved(tmp_path: Path) -> None:
    reader = await record(tmp_path, [(chat("go"), completion("x")), (call(1, amount=5), result(1, "ok"))])
    with pytest.raises(ReplayDivergenceError) as info:
        await ReplayStage(reader).on_request(Steps().ctx(call(1, amount=7)), call(1, amount=7))
    diff = info.value.diff
    assert diff["recorded_at_step"]["channel"] == "model"  # type: ignore[index]
    assert diff["compared_with_step"] == 1
    assert diff["field_diff"] == [
        {"path": "/params/arguments/amount", "change": "changed", "recorded": 5, "actual": 7}
    ]


async def test_diff_without_any_comparable_request(tmp_path: Path) -> None:
    reader = await record(tmp_path, [(chat("go"), completion("x"))])
    steps = Steps()
    steps.step = 5
    with pytest.raises(ReplayDivergenceError) as info:
        await ReplayStage(reader).on_request(steps.ctx(call(1)), call(1))
    assert info.value.diff["recorded_at_step"] is None
    assert info.value.diff["same_target"] == []
    assert info.value.diff["field_diff"] == []


async def test_diff_loads_blob_requests(tmp_path: Path) -> None:
    big = "x" * BLOB_THRESHOLD
    reader = await record(tmp_path, [(call(1, text=big), result(1, "ok"))])
    with pytest.raises(ReplayDivergenceError) as info:
        await ReplayStage(reader).on_request(Steps().ctx(call(1, text=big + "y")), call(1, text=big + "y"))
    assert info.value.diff["field_diff"][0]["path"] == "/params/arguments/text"  # type: ignore[index]


async def test_recorded_notifications_are_forwarded_to_the_replay_upstream(tmp_path: Path) -> None:
    reader = await record(tmp_path, [(note(), None), (call(1), result(1, "ok"))])
    stage, steps, upstream = ReplayStage(reader), Steps(), ReplayUpstream()
    ctx = steps.ctx(note())
    assert await stage.on_request(ctx, note()) is FORWARD
    assert await upstream.forward(ctx, note()) is None
    with pytest.raises(ReplayDivergenceError):
        await stage.on_request(steps.ctx(note("notifications/cancelled")), note("notifications/cancelled"))


async def test_request_and_notification_with_one_key_do_not_match(tmp_path: Path) -> None:
    body = json.dumps({"jsonrpc": "2.0", "method": "ping"}).encode()
    as_note = Frame(
        channel=Channel.TOOL, direction=Direction.TO_UPSTREAM, kind=FrameKind.NOTIFICATION, body=body
    )
    as_request = Frame(
        channel=Channel.TOOL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.REQUEST,
        body=json.dumps({"jsonrpc": "2.0", "id": 4, "method": "ping"}).encode(),
    )
    assert key_for(Channel.TOOL, as_note) == key_for(Channel.TOOL, as_request)
    reader = await record(tmp_path, [(as_note, None)])
    with pytest.raises(ReplayDivergenceError):
        await ReplayStage(reader).on_request(Steps().ctx(as_request), as_request)


async def test_unknown_frames_replay_only_on_identical_bytes(tmp_path: Path) -> None:
    big = b"[" + b"0," * BLOB_THRESHOLD + b"0]"
    reader = await record(tmp_path, [(unknown(b"[1,2]"), None), (unknown(big), None)])
    stage, steps = ReplayStage(reader), Steps()
    assert await stage.on_request(steps.ctx(unknown(b"[1,2]")), unknown(b"[1,2]")) is FORWARD
    assert await stage.on_request(steps.ctx(unknown(big)), unknown(big)) is FORWARD
    with pytest.raises(ReplayDivergenceError):
        await ReplayStage(reader).on_request(Steps().ctx(unknown(b"[1,3]")), unknown(b"[1,3]"))
    other_big = big[:-2] + b"1]"
    replay, fresh = ReplayStage(reader), Steps()
    await replay.on_request(fresh.ctx(unknown(b"[1,2]")), unknown(b"[1,2]"))
    with pytest.raises(ReplayDivergenceError):
        await replay.on_request(fresh.ctx(unknown(other_big)), unknown(other_big))


async def test_replay_upstream_refuses_requests() -> None:
    ctx = Steps().ctx(call(1))
    assert await ReplayUpstream().forward(ctx, unknown(b"x")) is None
    with pytest.raises(ReplayUpstreamError, match="step 0"):
        await ReplayUpstream().forward(ctx, call(1))


async def test_replay_on_response_passes_frames_through(tmp_path: Path) -> None:
    reader = await record(tmp_path, [(call(1), result(1, "ok"))])
    frame = result(1, "x")
    assert await ReplayStage(reader).on_response(Steps().ctx(call(1)), call(1), frame) is frame


async def test_a_broken_chain_is_never_replayed(tmp_path: Path) -> None:
    reader = await record(tmp_path, [(call(1), result(1, "ok"))])
    frames = tmp_path / "cassettes" / "sim" / REF.path() / "frames.jsonl"
    frames.write_bytes(frames.read_bytes().replace(b'"vt_ms":0', b'"vt_ms":1'))
    broken = FilesystemCassetteStore(tmp_path / "cassettes").reader(REF)
    with pytest.raises(CassetteError, match="hash chain"):
        ReplayStage(broken)
    with pytest.raises(CassetteError, match="hash chain"):
        ReplayThenLiveStage(broken, ListWriter())
    assert reader.verify_chain()


# ---------------------------------------------------------------- replay then live


async def test_replay_then_live_branches_at_the_first_miss(tmp_path: Path) -> None:
    reader = await record(
        tmp_path, [(note(), None), (call(1, a=1), result(1, "one")), (call(2, a=2), result(2, "two"))]
    )
    branch = FilesystemCassetteStore(tmp_path / "cassettes").writer(REF.__replace__(trial=1))
    stage, steps = ReplayThenLiveStage(reader, branch), Steps()
    assert stage.parent_hash == reader.manifest.trajectory_hash
    assert await stage.on_request(steps.ctx(note()), note()) is FORWARD
    served = await stage.on_request(steps.ctx(call(5, a=1)), call(5, a=1))
    assert isinstance(served, Respond)
    assert stage.branch_step is None
    live_request, live_response = call(6, a=3), result(6, "live")
    ctx = steps.ctx(live_request)
    assert await stage.on_request(ctx, live_request) is FORWARD
    assert stage.branch_step == 2
    assert await stage.on_response(ctx, live_request, live_response) is live_response
    after = call(7, a=2)
    after_ctx = steps.ctx(after)
    assert await stage.on_request(after_ctx, after) is FORWARD
    await stage.on_response(after_ctx, after, result(7, "live2"))
    late_note = note("notifications/cancelled")
    assert await stage.on_request(steps.ctx(late_note), late_note) is FORWARD
    branch.finish(
        lambda h, n: manifest(h, n).__replace__(parent=stage.parent_hash, branch_step=stage.branch_step)
    )
    written = FilesystemCassetteStore(tmp_path / "cassettes").reader(REF.__replace__(trial=1))
    assert written.verify_chain()
    assert [(r.step, r.request.kind) for r in written.steps()] == [
        (0, FrameKind.NOTIFICATION),
        (1, FrameKind.REQUEST),
        (2, FrameKind.REQUEST),
        (3, FrameKind.REQUEST),
        (4, FrameKind.NOTIFICATION),
    ]
    assert json.loads(written.response_frame(written.steps()[1]).body)["result"] == "one"  # type: ignore[union-attr]
    assert written.manifest.parent == reader.manifest.trajectory_hash
    assert written.manifest.branch_step == 2


async def test_replay_then_live_without_a_miss_hands_over_the_replayed_steps(tmp_path: Path) -> None:
    # Whether an unbranched run is written is the trial's decision: an agent that stops
    # inside the recording took these steps and no others.
    reader = await record(tmp_path, [(call(1), result(1, "one"))])
    writer = ListWriter()
    stage = ReplayThenLiveStage(reader, writer)
    decision = await stage.on_request(Steps().ctx(call(2)), call(2))
    assert isinstance(decision, Respond)
    assert stage.branch_step is None
    assert [(d.step, d.response) for d in writer.drafts] == [(0, decision.frame)]


async def test_a_request_recorded_without_a_response_is_a_miss(tmp_path: Path) -> None:
    # A crashed or timed-out trial leaves its last request unanswered: there is nothing
    # to serve, so strict replay diverges there and replay-then-live goes live.
    store = FilesystemCassetteStore(tmp_path / "cassettes")
    unanswered = store.writer(REF)
    unanswered.append(draft_for(Steps().ctx(call(1)), call(1), None))
    unanswered.finish(manifest)
    reader = store.reader(REF)
    with pytest.raises(ReplayDivergenceError):
        await ReplayStage(reader).on_request(Steps().ctx(call(1)), call(1))
    stage = ReplayThenLiveStage(reader, ListWriter())
    assert await stage.on_request(Steps().ctx(call(1)), call(1)) is FORWARD
    assert stage.branch_step == 0


async def test_replay_then_live_never_branches_on_a_notification(tmp_path: Path) -> None:
    # A notification has no response, so forwarding it is not going live: matched or
    # not, it is kept for the branch's prefix and the replay goes on.
    reader = await record(tmp_path, [(note(), None), (call(1, a=1), result(1, "one")), (call(2, a=2), None)])
    writer = ListWriter()
    stage, steps = ReplayThenLiveStage(reader, writer), Steps()
    assert await stage.on_request(steps.ctx(note()), note()) is FORWARD
    extra = note("notifications/roots/list_changed")
    assert await stage.on_request(steps.ctx(extra), extra) is FORWARD
    assert stage.branch_step is None
    miss = call(3, a=9)
    assert await stage.on_request(steps.ctx(miss), miss) is FORWARD
    assert stage.branch_step == 2
    assert [(d.step, d.request.kind, d.response) for d in writer.drafts] == [
        (0, FrameKind.NOTIFICATION, None),
        (1, FrameKind.NOTIFICATION, None),
    ]


# ---------------------------------------------------------------- factory


async def test_factory_builds_the_stage_for_each_mode(tmp_path: Path) -> None:
    reader = await record(tmp_path, [(call(1), result(1, "one"))])
    factory = CassetteStages()
    assert isinstance(factory(Mode.RECORD, ListWriter(), None), RecordStage)
    assert isinstance(factory(Mode.REPLAY, None, reader), ReplayStage)
    assert isinstance(factory(Mode.REPLAY_THEN_LIVE, ListWriter(), reader), ReplayThenLiveStage)


async def test_factory_refuses_missing_inputs_and_explore(tmp_path: Path) -> None:
    reader = await record(tmp_path, [(call(1), result(1, "one"))])
    factory = CassetteStages()
    with pytest.raises(StageInputError, match="writer"):
        factory(Mode.RECORD, None, reader)
    with pytest.raises(StageInputError, match="reader"):
        factory(Mode.REPLAY, ListWriter(), None)
    with pytest.raises(StageInputError, match="branch writer"):
        factory(Mode.REPLAY_THEN_LIVE, None, reader)
    with pytest.raises(UnsupportedModeError, match="explore"):
        factory(Mode.EXPLORE, ListWriter(), reader)


def test_gate_modes_exclude_record_and_explore() -> None:
    assert frozenset({Mode.REPLAY, Mode.REPLAY_THEN_LIVE}) == GATE_MODES
    assert Mode.EXPLORE not in GATE_MODES


def test_field_diff_handles_lists_types_and_limits() -> None:
    assert field_diff([1, 2, 3], [1, 5]) == [
        {"path": "/1", "change": "changed", "recorded": 2, "actual": 5},
        {"path": "/2", "change": "removed", "recorded": 3},
    ]
    assert field_diff({"a/b": [1]}, {"a/b": [1, 2]}) == [{"path": "/a~1b/1", "change": "added", "actual": 2}]
    assert field_diff({"x": 1}, {"x": True}) == [
        {"path": "/x", "change": "changed", "recorded": 1, "actual": True}
    ]
    assert field_diff({"x": 1}, {}) == [{"path": "/x", "change": "removed", "recorded": 1}]
    assert field_diff("a", "a") == []
    assert len(field_diff(list(range(200)), [])) == MAX_FIELD_CHANGES


def test_stages_satisfy_the_runtime_protocols() -> None:
    from flightdeck_core.types import Interceptor, Upstream

    assert isinstance(RecordStage(ListWriter()), Interceptor)
    assert isinstance(ReplayUpstream(), Upstream)


# ---------------------------------------------------------------- virtual time


async def test_strict_replay_diverges_when_the_same_request_comes_at_another_time(tmp_path: Path) -> None:
    """An agent that stops waiting out Retry-After sends identical bytes earlier."""
    reader = await record(tmp_path, [(call(1, a=1), result(1, "one"))])
    ctx = Steps().ctx(call(1, a=1))
    early = ctx.__replace__(virtual_time_ms=ctx.virtual_time_ms + 2000)
    with pytest.raises(ReplayDivergenceError) as info:
        await ReplayStage(reader).on_request(early, call(1, a=1))
    assert info.value.diff["timing"] == {"recorded_vt_ms": 0, "actual_vt_ms": 2000}
    on_time = await ReplayStage(reader).on_request(ctx, call(1, a=1))
    assert isinstance(on_time, Respond)


async def test_replay_then_live_branches_on_a_timing_difference(tmp_path: Path) -> None:
    reader = await record(tmp_path, [(call(1, a=1), result(1, "one"))])
    stage = ReplayThenLiveStage(reader, ListWriter())
    ctx = Steps().ctx(call(1, a=1)).__replace__(virtual_time_ms=7)
    assert await stage.on_request(ctx, call(1, a=1)) is FORWARD
    assert stage.branch_step == 0


async def test_replay_stages_report_each_served_step(tmp_path: Path) -> None:
    reader = await record(tmp_path, [(call(1, a=1), result(1, "one")), (call(2, a=2), result(2, "two"))])
    seen: list[int] = []
    stage, steps = ReplayStage(reader, lambda record: seen.append(record.step)), Steps()
    await stage.on_request(steps.ctx(call(1, a=1)), call(1, a=1))
    await stage.on_request(steps.ctx(call(2, a=2)), call(2, a=2))
    assert seen == [0, 1]
    branching = ReplayThenLiveStage(reader, ListWriter(), lambda record: seen.append(record.step))
    steps = Steps()
    await branching.on_request(steps.ctx(call(1, a=1)), call(1, a=1))
    assert seen == [0, 1, 0]
