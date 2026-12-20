"""Cassette stages: the Interceptor in the ``cassette`` slot, one per mode.

Every stage sees redacted requests and a Context whose request key was computed
over them. Frames without a paired response (notifications and unknown frames)
are complete when they are sent, so they are recorded on the request path with
response None; requests are recorded on the response path, which also sees
responses rendered from faults that later stages injected.
"""

from __future__ import annotations

from typing import Final

import msgspec

from flightdeck.cassette.divergence import divergence_diff
from flightdeck.cassette.errors import ReplayUpstreamError, StageInputError, UnsupportedModeError
from flightdeck.cassette.records import body_matches
from flightdeck.contracts.cassette import Mode, StepRecord
from flightdeck.contracts.errors import CassetteError, ReplayDivergenceError
from flightdeck.contracts.ports import ServedHook, StepDraft, TrajectoryReader, TrajectoryWriter
from flightdeck_core.jsonrpc import JsonRpcError, request_id, with_id
from flightdeck_core.types import FORWARD, Channel, Context, Decision, Frame, FrameKind, Interceptor, Respond

__all__ = [
    "GATE_MODES",
    "CassetteStages",
    "RecordStage",
    "ReplayStage",
    "ReplayThenLiveStage",
    "ReplayUpstream",
    "draft_for",
]

GATE_MODES: Final[frozenset[Mode]] = frozenset({Mode.REPLAY, Mode.REPLAY_THEN_LIVE})
"""The only modes the gate may use: both match exactly. ``explore`` is excluded."""


def draft_for(ctx: Context, request: Frame, response: Frame | None) -> StepDraft:
    """The step this exchange adds to the trajectory, with the response's faults."""
    return StepDraft(
        step=ctx.step_index,
        channel=ctx.channel,
        era=ctx.era,
        key=ctx.request_key,
        occurrence=ctx.occurrence,
        vt_ms=ctx.virtual_time_ms,
        request=request,
        response=response,
        faults=() if response is None else response.faults,
    )


class RecordStage:
    """Forwards everything and appends every exchange to the writer."""

    __slots__ = ("_writer",)

    def __init__(self, writer: TrajectoryWriter) -> None:
        self._writer = writer

    async def on_request(self, ctx: Context, frame: Frame) -> Decision:
        if frame.kind is not FrameKind.REQUEST:
            self._writer.append(draft_for(ctx, frame, None))
        return FORWARD

    async def on_response(self, ctx: Context, request: Frame, response: Frame) -> Frame:
        if request.kind is FrameKind.REQUEST:
            self._writer.append(draft_for(ctx, request, response))
        return response


class ReplayStage:
    """Answers every request from the recording; a miss raises ReplayDivergenceError.

    Pair it with ReplayUpstream: notifications that match the recording are
    forwarded there and absorbed.
    """

    __slots__ = ("_on_served", "_reader")

    def __init__(self, reader: TrajectoryReader, on_served: ServedHook | None = None) -> None:
        _require_intact(reader)
        self._reader = reader
        self._on_served = on_served

    async def on_request(self, ctx: Context, frame: Frame) -> Decision:
        record = _match(self._reader, ctx, frame)
        if record is None:
            raise ReplayDivergenceError(ctx.step_index, _diff(self._reader, ctx, frame))
        response = _serve(self._reader, ctx, frame, record)
        _served(self._on_served, record)
        return _decision(response)

    async def on_response(
        self,
        ctx: Context,  # noqa: ARG002 - the Interceptor protocol fixes the signature
        request: Frame,  # noqa: ARG002 - the Interceptor protocol fixes the signature
        response: Frame,
    ) -> Frame:
        return response


class ReplayThenLiveStage:
    """Replays until the first miss, then forwards and records a branch.

    The branch writer receives the replayed prefix when the first miss happens
    and every step after it, so the branch is a complete trajectory. Its
    manifest should carry ``parent_hash`` and ``branch_step``. If nothing misses,
    the writer receives nothing and there is no branch to finish.

    Only a request can miss. Frames without a paired response (notifications and
    unknown frames) are forwarded, matched or not, because the live dependency
    may need them later (``notifications/initialized`` completes the MCP
    handshake), and kept in the prefix; they never start a branch, since
    forwarding one runs nothing live and the agent sees no answer to it.
    """

    __slots__ = ("_branch_step", "_on_served", "_parent_hash", "_prefix", "_reader", "_writer")

    def __init__(
        self,
        reader: TrajectoryReader,
        branch_writer: TrajectoryWriter,
        on_served: ServedHook | None = None,
    ) -> None:
        _require_intact(reader)
        self._reader = reader
        self._writer = branch_writer
        self._on_served = on_served
        self._parent_hash = reader.manifest.trajectory_hash
        self._branch_step: int | None = None
        self._prefix: list[StepDraft] = []

    @property
    def parent_hash(self) -> str:
        """Trajectory hash of the recording this run replays from."""
        return self._parent_hash

    @property
    def branch_step(self) -> int | None:
        """Step of the first miss, or None while everything has matched."""
        return self._branch_step

    async def on_request(self, ctx: Context, frame: Frame) -> Decision:
        if self._branch_step is None:
            record = _match(self._reader, ctx, frame)
            if record is not None:
                response = _serve(self._reader, ctx, frame, record)
                self._prefix.append(draft_for(ctx, frame, response))
                _served(self._on_served, record)
                return _decision(response)
            if frame.kind is not FrameKind.REQUEST:
                self._prefix.append(draft_for(ctx, frame, None))
                return FORWARD
            self._start_branch(ctx.step_index)
        if frame.kind is not FrameKind.REQUEST:
            self._writer.append(draft_for(ctx, frame, None))
        return FORWARD

    async def on_response(self, ctx: Context, request: Frame, response: Frame) -> Frame:
        if self._branch_step is not None and request.kind is FrameKind.REQUEST:
            self._writer.append(draft_for(ctx, request, response))
        return response

    def _start_branch(self, step: int) -> None:
        self._branch_step = step
        for draft in self._prefix:
            self._writer.append(draft)
        self._prefix.clear()


class ReplayUpstream:
    """The upstream of a strict replay: absorbs notifications, refuses requests.

    A request can only reach it if a stage forwarded something replay should
    have answered, which is a bug, never a reason to go live.
    """

    __slots__ = ()

    async def forward(self, ctx: Context, request: Frame) -> Frame | None:
        if request.kind is FrameKind.REQUEST:
            raise ReplayUpstreamError(f"step {ctx.step_index}: a request reached the replay upstream")
        return None


class CassetteStages:
    """Implements flightdeck.contracts.ports.CassetteStageFactory."""

    __slots__ = ()

    def __call__(
        self,
        mode: Mode,
        writer: TrajectoryWriter | None,
        reader: TrajectoryReader | None,
        *,
        on_served: ServedHook | None = None,
    ) -> Interceptor:
        if mode is Mode.RECORD:
            return RecordStage(_required(writer, "a writer", mode))
        if mode is Mode.REPLAY:
            return ReplayStage(_required(reader, "a reader", mode), on_served)
        if mode is Mode.REPLAY_THEN_LIVE:
            return ReplayThenLiveStage(
                _required(reader, "a reader", mode), _required(writer, "a branch writer", mode), on_served
            )
        raise UnsupportedModeError(f"cassette mode {mode.value!r} is not available")


def _match(reader: TrajectoryReader, ctx: Context, frame: Frame) -> StepRecord | None:
    """The recorded step for this exchange, or None.

    Exact only (I1): the same (channel, key, occurrence) and the same frame kind
    (a notification and a request can share a key, since the id is not hashed).
    Keyless frames match only on their exact bytes. The virtual time must match
    too: it advances only when the agent waits, so an unchanged agent reproduces
    it exactly, and an agent that stops honouring Retry-After or backoff sends
    the same bytes at a different time. Serving it the recording would hide that.
    """
    record = reader.lookup(ctx.channel, ctx.request_key, ctx.occurrence)
    if record is None or record.request.kind is not frame.kind or record.vt_ms != ctx.virtual_time_ms:
        return None
    if not record.key and not body_matches(record.request.body, frame.body):
        return None
    return record


def _diff(reader: TrajectoryReader, ctx: Context, frame: Frame) -> dict[str, object]:
    diff = divergence_diff(reader, ctx, frame)
    same_request = reader.lookup(ctx.channel, ctx.request_key, ctx.occurrence)
    if same_request is not None and same_request.vt_ms != ctx.virtual_time_ms:
        diff["timing"] = {"recorded_vt_ms": same_request.vt_ms, "actual_vt_ms": ctx.virtual_time_ms}
    return diff


def _serve(reader: TrajectoryReader, ctx: Context, frame: Frame, record: StepRecord) -> Frame | None:
    """The recorded response, carrying the current request's JSON-RPC id on the tool channel."""
    response = reader.response_frame(record)
    if response is None or ctx.channel is not Channel.TOOL or frame.kind is not FrameKind.REQUEST:
        return response
    try:
        body = with_id(response.body, request_id(frame.body))
    except JsonRpcError:
        # A recorded response that is not a JSON-RPC object (for example one
        # truncated by an injected fault) is served exactly as recorded.
        return response
    return response if body is response.body else msgspec.structs.replace(response, body=body)


def _served(hook: ServedHook | None, record: StepRecord) -> None:
    if hook is not None:
        hook(record)


def _decision(response: Frame | None) -> Decision:
    return FORWARD if response is None else Respond(response)


def _require_intact(reader: TrajectoryReader) -> None:
    if not reader.verify_chain():
        raise CassetteError("the recorded hash chain does not verify; refusing to replay")


def _required[T](value: T | None, what: str, mode: Mode) -> T:
    if value is None:
        raise StageInputError(f"cassette mode {mode.value!r} needs {what}")
    return value
