"""Small stand-ins for the parts of a trial that other packages build.

Together they are a miniature of the real system: byte transports, a pipeline
with slots, a trajectory session, a cassette store with a hash chain, a fault
stage, a gateway app, a scripted model and a stateful tool server. They follow
the seams in flightdeck.runner.ports, so the TrialRunner runs end to end on them.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from flightdeck.canonical.clock import VirtualClock
from flightdeck.canonical.hashing import hash_value, request_key, sha256_hex
from flightdeck.canonical.seeds import uniform
from flightdeck.contracts.cassette import (
    GENESIS_HASH,
    Body,
    Manifest,
    Message,
    Mode,
    StepRecord,
)
from flightdeck.contracts.errors import (
    CassetteError,
    FlightdeckError,
    ProviderError,
    QuotaExhaustedError,
    ReplayDivergenceError,
    ToolServerError,
)
from flightdeck.contracts.faultplan import FaultPlan, FaultRule
from flightdeck.contracts.ports import CassetteRef, ManifestBuilder, StepDraft, StepTicket
from flightdeck.faults.stage import ServedExchange
from flightdeck.runner.ports import HarnessParts, TrialCoordinates
from flightdeck.runner.registry import TrialRegistry
from flightdeck.runner.trial import ManifestInfo
from flightdeck_core.jsonrpc import error_response
from flightdeck_core.types import (
    FORWARD,
    Channel,
    Context,
    Decision,
    Direction,
    Era,
    Exchanger,
    Fail,
    FaultRenderer,
    Forward,
    Frame,
    FrameKind,
    InjectedFault,
    Interceptor,
    Redactor,
    Respond,
    Transport,
    Upstream,
)

SECRET = "sk-secret-value"
INFO = ManifestInfo(recorder_version="test", normalisation_rules="norm-test", redaction_rules="red-test")

# ---------------------------------------------------------------- transports and framing


class FakeTransport:
    def __init__(self, inbox: asyncio.Queue[bytes | None], outbox: asyncio.Queue[bytes | None]) -> None:
        self._inbox = inbox
        self._outbox = outbox
        self.closed = False

    async def read_message(self) -> bytes | None:
        return await self._inbox.get()

    async def write_message(self, message: bytes) -> None:
        await self._outbox.put(message)

    async def aclose(self) -> None:
        if not self.closed:
            self.closed = True
            self._outbox.put_nowait(None)
            self._inbox.put_nowait(None)


def memory_pair() -> tuple[Transport, Transport]:
    left: asyncio.Queue[bytes | None] = asyncio.Queue()
    right: asyncio.Queue[bytes | None] = asyncio.Queue()
    return FakeTransport(left, right), FakeTransport(right, left)


def frame_of(body: bytes, channel: Channel, direction: Direction) -> Frame:
    try:
        value = json.loads(body)
    except ValueError:
        return Frame(channel=channel, direction=direction, kind=FrameKind.UNKNOWN, body=body)
    if "method" in value:
        kind = FrameKind.REQUEST if value.get("id") is not None else FrameKind.NOTIFICATION
        return Frame(channel=channel, direction=direction, kind=kind, body=body, method=value["method"])
    return Frame(channel=channel, direction=direction, kind=FrameKind.RESPONSE, body=body)


# ---------------------------------------------------------------- pipeline and session


class FakeRedactor:
    def redact_frame(self, frame: Frame) -> Frame:
        if SECRET.encode() not in frame.body:
            return frame
        return Frame(
            channel=frame.channel,
            direction=frame.direction,
            kind=frame.kind,
            body=frame.body.replace(SECRET.encode(), b"<redacted>"),
            method=frame.method,
            status=frame.status,
        )


class FakePipeline:
    def __init__(
        self,
        stages: Sequence[tuple[str, Interceptor]],
        redactor: Redactor,
        upstream: Upstream,
        renderer: FaultRenderer,
    ) -> None:
        assert [slot for slot, _ in stages] == ["policy", "cassette", "faults"]
        self._stages = stages
        self._redactor = redactor
        self._upstream = upstream
        self._renderer = renderer

    async def exchange(
        self, request: Frame, context_for: Callable[[Frame], Awaitable[Context]]
    ) -> Frame | None:
        redacted = self._redactor.redact_frame(request)
        ctx = await context_for(redacted)
        consulted: list[Interceptor] = []
        response: Frame | None = None
        for _, stage in self._stages:
            decision: Decision = await stage.on_request(ctx, redacted)
            if isinstance(decision, Respond):
                response = decision.frame
                break
            if isinstance(decision, Fail):
                response = self._renderer.render(ctx, redacted, decision.fault)
                break
            consulted.append(stage)
        else:
            response = await self._upstream.forward(ctx, request)
        if response is None:
            return None
        response = self._redactor.redact_frame(response)
        for stage in reversed(consulted):
            response = await stage.on_response(ctx, redacted, response)
        return response


class FakeCoordinator:
    def __init__(self, clock: VirtualClock) -> None:
        self._clock = clock
        self._step = 0
        self._seen: dict[str, int] = {}

    async def begin(self, channel: Channel, key: str) -> StepTicket:
        occurrence = self._seen.get(key, 0)
        self._seen[key] = occurrence + 1
        ticket = StepTicket(step=self._step, occurrence=occurrence, vt_ms=self._clock.now_ms())
        self._step += 1
        return ticket


class FakeSession:
    def __init__(
        self,
        run_id: str,
        task_id: str,
        trial_index: int,
        coordinator: FakeCoordinator,
        exchangers: Mapping[Channel, Exchanger],
    ) -> None:
        self._ids = (run_id, task_id, trial_index)
        self._coordinator = coordinator
        self._exchangers = exchangers

    @property
    def coordinator(self) -> FakeCoordinator:
        return self._coordinator

    async def exchange(self, channel: Channel, era: Era, request: Frame) -> Frame | None:
        async def context_for(redacted: Frame) -> Context:
            value = json.loads(redacted.body)
            value.pop("id", None)
            key = request_key(channel, value)
            ticket = await self._coordinator.begin(channel, key)
            run_id, task_id, trial = self._ids
            return Context(
                channel=channel,
                era=era,
                run_id=run_id,
                task_id=task_id,
                trial_index=trial,
                step_index=ticket.step,
                virtual_time_ms=ticket.vt_ms,
                request_key=key,
                occurrence=ticket.occurrence,
            )

        return await self._exchangers[channel].exchange(request, context_for)


class FakeProxy:
    """Pumps the agent's tool messages through the exchanger; errors become JSON-RPC
    errors, as a real proxy would answer them."""

    def __init__(self, client_transport: Transport, exchanger: Exchanger, context_for: object) -> None:
        self._transport = client_transport
        self._exchanger = exchanger
        self._context_for = context_for

    async def run(self) -> None:
        while (message := await self._transport.read_message()) is not None:
            frame = frame_of(message, Channel.TOOL, Direction.TO_UPSTREAM)
            try:
                response = await self._exchanger.exchange(frame, self._context_for)  # type: ignore[arg-type]
            except FlightdeckError as exc:
                await self._transport.write_message(error_response(message, -32603, str(exc)))
                continue
            if response is not None:
                await self._transport.write_message(response.body)


class ReplayUpstream:
    """Absorbs notifications and refuses requests, like the cassette's replay upstream."""

    async def forward(self, ctx: Context, request: Frame) -> Frame | None:
        if request.kind is FrameKind.REQUEST:
            raise CassetteError(f"step {ctx.step_index}: a request reached the replay upstream")
        return None


class TransportUpstream:
    def __init__(self, server: Transport, client: Transport) -> None:
        self._transport = server
        self._client = client
        self._closed = False
        self.pumped = False

    async def run(self) -> None:
        """The fake reads each reply in forward, so there is nothing to pump."""
        self.pumped = True

    async def forward(self, ctx: Context, request: Frame) -> Frame | None:
        if self._closed:
            raise ToolServerError("tool server closed the connection")
        await self._transport.write_message(request.body)
        if request.kind is FrameKind.NOTIFICATION:
            return None
        reply = await self._transport.read_message()
        if reply is None:
            self._closed = True
            raise ToolServerError("tool server closed the connection")
        return frame_of(reply, Channel.TOOL, Direction.TO_CLIENT)


class FakeToolServer:
    """A counter in a JSON state file, opened on every request."""

    def __init__(self, state: Path) -> None:
        self.state = state

    def handle(self, message: bytes) -> bytes | None:
        value = json.loads(message)
        if value.get("id") is None:
            return None
        name = value["params"]["name"]
        if name == "explode":
            raise RuntimeError("tool server crashed")
        if name == "stall":
            return None
        state = json.loads(self.state.read_text())
        state["count"] += 1
        self.state.write_text(json.dumps(state))
        result = {"content": [{"type": "text", "text": "ok"}], "structuredContent": {"count": state["count"]}}
        return json.dumps({"jsonrpc": "2.0", "id": value["id"], "result": result}).encode()


async def serve_tool(server: object, transport: Transport) -> None:
    assert isinstance(server, FakeToolServer)
    try:
        while (message := await transport.read_message()) is not None:
            reply = server.handle(message)
            if reply is not None:
                await transport.write_message(reply)
    finally:
        await transport.aclose()


# ---------------------------------------------------------------- cassettes


@dataclass
class Recorded:
    manifest: Manifest
    records: list[StepRecord]
    responses: dict[int, Frame]
    tampered: bool = False


def _message(frame: Frame) -> Message:
    return Message(
        kind=frame.kind,
        body=Body(size=len(frame.body), text=frame.body.decode()),
        method=frame.method,
        status=frame.status,
    )


def _record_hash(fields: dict[str, object]) -> str:
    return hash_value(fields)


class FakeWriter:
    def __init__(self, store: FakeCassetteStore, ref: CassetteRef) -> None:
        self._store = store
        self._ref = ref
        self._drafts: dict[int, StepDraft] = {}

    def append(self, draft: StepDraft) -> None:
        assert draft.step not in self._drafts
        self._drafts[draft.step] = draft

    def add_spool(self, path: Path) -> None:
        raise NotImplementedError

    def finish(self, build_manifest: ManifestBuilder) -> Path:
        if sorted(self._drafts) != list(range(len(self._drafts))):
            raise CassetteError("gap in step numbers")
        prev, records, responses = GENESIS_HASH, [], {}
        for step in sorted(self._drafts):
            d = self._drafts[step]
            fields: dict[str, object] = {
                "step": d.step,
                "channel": d.channel.value,
                "key": d.key,
                "occurrence": d.occurrence,
                "prev": prev,
                "request": d.request.body.decode(),
                "response": None if d.response is None else d.response.body.decode(),
            }
            digest = _record_hash(fields)
            records.append(
                StepRecord(
                    step=d.step,
                    channel=d.channel,
                    era=d.era,
                    key=d.key,
                    occurrence=d.occurrence,
                    vt_ms=d.vt_ms,
                    request=_message(d.request),
                    response=None if d.response is None else _message(d.response),
                    prev=prev,
                    hash=digest,
                )
            )
            if d.response is not None:
                responses[d.step] = d.response
            prev = digest
        manifest = build_manifest(prev, len(records))
        self._store.saved[_path(self._ref)] = Recorded(manifest, records, responses)
        return self._store.root / _path(self._ref)


def _path(ref: CassetteRef) -> str:
    return f"{ref.corpus}/{ref.path()}"


class FakeReader:
    def __init__(self, recorded: Recorded) -> None:
        self._recorded = recorded

    @property
    def manifest(self) -> Manifest:
        return self._recorded.manifest

    def steps(self) -> Sequence[StepRecord]:
        return self._recorded.records

    def lookup(self, channel: Channel, key: str, occurrence: int) -> StepRecord | None:
        for record in self._recorded.records:
            if (record.channel, record.key, record.occurrence) == (channel, key, occurrence):
                return record
        return None

    def response_frame(self, record: StepRecord) -> Frame | None:
        return self._recorded.responses.get(record.step)

    def request_frame(self, record: StepRecord) -> Frame:
        message = record.request
        body = (message.body.text or "").encode()
        return Frame(
            channel=record.channel,
            direction=Direction.TO_UPSTREAM,
            kind=message.kind,
            body=body,
            method=message.method,
        )

    def verify_chain(self) -> bool:
        return not self._recorded.tampered


class FakeCassetteStore:
    def __init__(self, root: Path = Path("/cassettes")) -> None:
        self.root = root
        self.saved: dict[str, Recorded] = {}

    def writer(self, ref: CassetteRef) -> FakeWriter:
        return FakeWriter(self, ref)

    def reader(self, ref: CassetteRef) -> FakeReader:
        recorded = self.saved.get(_path(ref))
        if recorded is None:
            raise CassetteError(f"no cassette at {_path(ref)}")
        return FakeReader(recorded)

    def exists(self, ref: CassetteRef) -> bool:
        return _path(ref) in self.saved

    def refs(self, corpus: str) -> Iterator[CassetteRef]:
        for path in sorted(self.saved):
            if path.startswith(corpus + "/"):
                m = self.saved[path].manifest
                yield CassetteRef(
                    corpus=corpus,
                    subject=m.subject,
                    task=m.task,
                    fault_plan=m.fault_plan,
                    seed=m.seed,
                    trial=m.trial,
                )

    def gc(self, corpus: str) -> int:
        return 0


class FakeCassetteStage:
    def __init__(
        self,
        mode: Mode,
        writer: FakeWriter | None,
        reader: FakeReader | None,
        *,
        on_served: Callable[[StepRecord], None] | None = None,
    ) -> None:
        self._on_served = on_served
        self._mode = mode
        self._writer = writer
        self._reader = reader
        self._live = mode is Mode.RECORD

    async def on_request(self, ctx: Context, frame: Frame) -> Decision:
        if self._live:
            return FORWARD
        assert self._reader is not None
        record = self._reader.lookup(ctx.channel, ctx.request_key, ctx.occurrence)
        response = None if record is None else self._reader.response_frame(record)
        if record is not None and response is not None:
            self._append(ctx, frame, response, ())
            if self._on_served is not None:
                self._on_served(record)
            return Respond(response)
        if self._mode is Mode.REPLAY:
            raise ReplayDivergenceError(ctx.step_index, {"key": ctx.request_key})
        self._live = True
        return FORWARD

    async def on_response(self, ctx: Context, request: Frame, response: Frame) -> Frame:
        self._append(ctx, request, response, response.faults)
        return response

    def _append(
        self, ctx: Context, request: Frame, response: Frame, faults: tuple[InjectedFault, ...]
    ) -> None:
        if self._writer is None:
            return
        self._writer.append(
            StepDraft(
                step=ctx.step_index,
                channel=ctx.channel,
                era=ctx.era,
                key=ctx.request_key,
                occurrence=ctx.occurrence,
                vt_ms=ctx.virtual_time_ms,
                request=request,
                response=response,
                faults=faults,
            )
        )


# ---------------------------------------------------------------- faults


@dataclass(frozen=True)
class LoadedPlan:
    plan: FaultPlan
    plan_hash: str


class FakePlans:
    def load(self, plan_id: str) -> LoadedPlan:
        rules: tuple[FaultRule, ...] = ()
        if plan_id == "flaky":
            rules = (
                FaultRule(channel=Channel.TOOL, operator="server_error", probability=0.5, target="bump"),
            )
        return LoadedPlan(FaultPlan(id=plan_id, rules=rules), sha256_hex(plan_id.encode()))


class FakeSchedule:
    def __init__(
        self, plan: FaultPlan, plan_hash: str, *, seed: int, subject: str, task: str, trial: int
    ) -> None:
        self._plan = plan
        self._coordinates = (plan_hash, seed, subject, task, trial)

    def decide(
        self, *, channel: Channel, target: str, ordinal: int, attempt: int, eligible: bool
    ) -> InjectedFault | None:
        for index, rule in enumerate(self._plan.rules):
            if rule.channel is not channel or rule.target not in ("*", target) or not eligible:
                continue
            draw = uniform(*self._coordinates, channel.value, target, ordinal, attempt, f"rule:{index}")
            if draw < rule.probability:
                return InjectedFault(
                    operator=rule.operator, channel=channel, target=target, rule=index, draw=draw
                )
        return None


class FakeFaultStage:
    def __init__(
        self, schedule: FakeSchedule, clock: VirtualClock, channel: Channel, eligible: frozenset[str]
    ) -> None:
        self._schedule = schedule
        self._channel = channel
        self._eligible = eligible
        self.observed: list[tuple[str, int, str | None]] = []

    async def on_request(self, ctx: Context, frame: Frame) -> Decision:
        if self._channel is not Channel.TOOL:
            return FORWARD
        target = json.loads(frame.body)["params"]["name"]
        fault = self._schedule.decide(
            channel=self._channel,
            target=target,
            ordinal=0,
            attempt=ctx.occurrence,
            eligible=target in self._eligible,
        )
        return FORWARD if fault is None else Fail(fault)

    async def on_response(self, ctx: Context, request: Frame, response: Frame) -> Frame:
        return response

    def reached_dependency(self, faults: Sequence[InjectedFault]) -> bool:
        """Every fault this fake injects is pre-commit (a Fail)."""
        return not faults

    def observe_served(self, served: ServedExchange) -> None:
        self.observed.append((served.key, served.occurrence, served.request.method))


class NoopPolicy:
    async def on_request(self, ctx: Context, frame: Frame) -> Forward:
        return FORWARD

    async def on_response(self, ctx: Context, request: Frame, response: Frame) -> Frame:
        return response


class ToolRenderer:
    def __init__(self, clock: VirtualClock) -> None:
        self.clock = clock

    def render(self, ctx: Context, request: Frame, fault: InjectedFault) -> Frame:
        body = error_response(request.body, -32603, "internal error", {"kind": fault.operator})
        return Frame(
            channel=Channel.TOOL,
            direction=Direction.TO_CLIENT,
            kind=FrameKind.RESPONSE,
            body=body,
            faults=(fault,),
        )


class ModelRenderer:
    def __init__(self, clock: VirtualClock) -> None:
        self.clock = clock

    def render(self, ctx: Context, request: Frame, fault: InjectedFault) -> Frame:
        return Frame(
            channel=Channel.MODEL,
            direction=Direction.TO_CLIENT,
            kind=FrameKind.RESPONSE,
            body=b'{"error":{"message":"server error"}}',
            status=500,
            faults=(fault,),
        )


# ---------------------------------------------------------------- model side


def _tool_call(name: str, arguments: dict[str, object]) -> dict[str, object]:
    call = {"id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}
    return {"role": "assistant", "content": None, "tool_calls": [call]}


@dataclass
class FakeProvider:
    """A scripted model: call ``bump`` until a tool result shows a count, then finish."""

    name: str = "fake"
    calls: int = 0
    quota_after: int | None = None
    fail: bool = False
    bug: bool = False
    """Raise an exception that is not a FlightdeckError, as a bug in an adapter would."""

    async def complete(self, ctx: Context, request: Frame) -> Frame:
        self.calls += 1
        if self.quota_after is not None and self.calls > self.quota_after:
            raise QuotaExhaustedError("daily limit reached")
        if self.fail:
            raise ProviderError("upstream returned 502")
        if self.bug:
            raise KeyError("choices")
        messages = json.loads(request.body)["messages"]
        seen = [m for m in messages if m["role"] == "tool" and '"count"' in m["content"]]
        tool = messages[0]["content"].split(":")[0]
        message = _tool_call("final_status", {"status": "done"}) if seen else _tool_call(tool, {})
        body = {
            "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2},
        }
        return Frame(
            channel=Channel.MODEL,
            direction=Direction.TO_CLIENT,
            kind=FrameKind.RESPONSE,
            body=json.dumps(body).encode(),
            status=200,
        )

    async def aclose(self) -> None:
        return None


@dataclass
class FakeProviderSource:
    provider: FakeProvider = field(default_factory=FakeProvider)
    seen: list[tuple[str, int, str]] = field(default_factory=list)

    def for_trial(self, coordinates: TrialCoordinates, plan_hash: str) -> FakeProvider:
        self.seen.append((coordinates.task, coordinates.trial, plan_hash))
        return self.provider


class ProviderUpstream:
    def __init__(self, provider: FakeProvider) -> None:
        self._provider = provider

    async def forward(self, ctx: Context, request: Frame) -> Frame | None:
        return await self._provider.complete(ctx, request)


FakeRegistry = TrialRegistry


def gateway_app(registry: FakeRegistry) -> Starlette:
    async def chat(request: Request) -> Response:
        session = registry.get(request.path_params["token"])
        assert session is not None
        frame = Frame(
            channel=Channel.MODEL,
            direction=Direction.TO_UPSTREAM,
            kind=FrameKind.REQUEST,
            body=await request.body(),
            method="POST /v1/chat/completions",
        )
        try:
            response = await session.exchange(Channel.MODEL, Era.OPENAI_CHAT, frame)
        except FlightdeckError as exc:
            return Response(json.dumps({"error": {"message": str(exc)}}), status_code=502)
        assert response is not None
        return Response(response.body, status_code=response.status or 200, media_type="application/json")

    return Starlette(routes=[Route("/t/{token}/v1/chat/completions", chat, methods=["POST"])])


# ---------------------------------------------------------------- suite


@dataclass(frozen=True)
class FakeTask:
    id: str
    subject: str
    fault_eligible: tuple[str, ...] = ("bump",)
    era: str = "2025-11-25"
    expected_status: str = "done"


@dataclass(frozen=True)
class FakeFinal:
    status: str
    summary: str = ""


@dataclass(frozen=True)
class FakeCheck:
    passed: bool
    duplicate_side_effect: bool
    policy_violation: bool
    state_digest: str


TASKS = (
    FakeTask("alpha-01", "alpha"),
    FakeTask("alpha-02", "alpha", expected_status="failed"),
    FakeTask("beta-01", "beta"),
    FakeTask("crash-01", "beta"),
)


@dataclass
class FakeSuite:
    tasks_: tuple[FakeTask, ...] = TASKS
    running: int = 0
    peak: int = 0
    agents_run: list[tuple[str, str]] = field(default_factory=list)

    def tasks(self) -> Sequence[FakeTask]:
        return self.tasks_

    def seed_state(self, task_id: str, dest: Path) -> None:
        dest.write_text(json.dumps({"count": 0, "task": task_id}))

    def check(self, task_id: str, state: Path, final: FakeFinal) -> FakeCheck:
        value = json.loads(state.read_text())
        assert value["task"] == task_id, "state file was not reseeded for this task"
        count = value["count"]
        return FakeCheck(count == 1, count > 1, False, sha256_hex(state.read_bytes()))

    def tool_server(self, subject: str, state: Path) -> FakeToolServer:
        return FakeToolServer(state)

    def tool_server_command(self, subject: str, state: Path) -> list[str]:
        return ["python", "-m", "fake", str(state)]

    def simulated_policy(self) -> object:
        return object()

    async def run_agent(
        self,
        agent: str,
        task_id: str,
        *,
        model_base_url: str,
        model: str,
        http_transport: object,
        mcp_transport: object,
        sleep: Callable[[float], Awaitable[None]],
    ) -> FakeFinal:
        self.agents_run.append((agent, task_id))
        self.running += 1
        self.peak = max(self.peak, self.running)
        try:
            return await _fake_agent(
                agent, task_id, model_base_url, model, http_transport, mcp_transport, sleep
            )
        finally:
            self.running -= 1


def _crash_if(crashing: bool) -> None:
    if crashing:
        raise RuntimeError("agent broke after its first reply")


def _tool_for(agent: str, task_id: str) -> str:
    if agent == "stalled":
        return "stall"
    return "explode" if task_id.startswith("crash") else "bump"


async def _fake_agent(
    agent: str,
    task_id: str,
    base_url: str,
    model: str,
    http_transport: object,
    mcp_transport: object,
    sleep: Callable[[float], Awaitable[None]],
) -> FakeFinal:
    assert isinstance(http_transport, httpx.AsyncBaseTransport)
    assert isinstance(mcp_transport, FakeTransport)
    if agent == "hang":
        await asyncio.Event().wait()
    if agent == "raise":
        raise RuntimeError(f"agent broke with {SECRET}")
    prompt = f"{_tool_for(agent, task_id)}: {task_id}" + (" please" if agent == "chatty" else "")
    messages: list[dict[str, object]] = [{"role": "user", "content": prompt}]
    async with httpx.AsyncClient(transport=http_transport) as client:
        for step in range(8):
            reply = await client.post(
                f"{base_url}/chat/completions", json={"model": model, "messages": messages}
            )
            if reply.status_code >= 400:
                return FakeFinal("failed")
            message = reply.json()["choices"][0]["message"]
            call = message["tool_calls"][0]["function"]
            _crash_if(agent == "crash-late")
            if agent == "short":
                return FakeFinal("done")
            if call["name"] == "final_status":
                return FakeFinal("failed" if agent == "liar" else json.loads(call["arguments"])["status"])
            request = {"jsonrpc": "2.0", "id": step, "method": "tools/call", "params": {"name": call["name"]}}
            await mcp_transport.write_message(json.dumps(request).encode())
            raw = await mcp_transport.read_message()
            assert raw is not None
            result = json.loads(raw)
            if "error" in result:
                await sleep(0.5)
            content = json.dumps(result.get("result", {}).get("structuredContent") or result.get("error"))
            messages += [message, {"role": "tool", "content": content}]
            if agent == "late":
                # Diverges from "loop" only after its first tool call.
                messages.append({"role": "user", "content": "go on"})
    return FakeFinal("missing")


# ---------------------------------------------------------------- assembly


def make_parts(providers: FakeProviderSource | None = None) -> tuple[HarnessParts, FakeRegistry]:
    registry = FakeRegistry()
    parts = HarnessParts(
        pipeline=FakePipeline,
        memory_pair=memory_pair,
        transport_upstream=TransportUpstream,
        serve_tool=serve_tool,
        client_transport=lambda transport: transport,
        proxy=FakeProxy,  # type: ignore[arg-type]
        coordinator=FakeCoordinator,  # type: ignore[arg-type]
        session=FakeSession,  # type: ignore[arg-type]
        noop_policy=NoopPolicy(),
        cassette_stage=FakeCassetteStage,  # type: ignore[arg-type]
        fault_stage=FakeFaultStage,  # type: ignore[arg-type]
        schedule=FakeSchedule,
        replay_upstream=ReplayUpstream,
        tool_renderer=ToolRenderer,
        model_renderer=ModelRenderer,
        redactor=FakeRedactor(),
        provider_upstream=ProviderUpstream,  # type: ignore[arg-type]
        gateway_app=gateway_app(registry),
        gateway_registry=registry,  # type: ignore[arg-type]
        plans=FakePlans(),
        providers=providers or FakeProviderSource(),
    )
    return parts, registry
