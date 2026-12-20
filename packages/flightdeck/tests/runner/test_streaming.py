"""Streamed model calls (``"stream": true``) through the real components: the gateway,
the pipeline with redaction, cassette and fault stages, the simulated model and an
OpenAI-compatible provider talking to an upstream on loopback.

The loop agent does not stream, so its model transport is wrapped: StreamingClient
adds ``"stream": true`` and ``stream_options.include_usage`` to every chat request,
checks that the answer is a well-formed event stream of chat.completion.chunk
events ending with ``data: [DONE]``, and hands the agent the completion the chunks
make up. The checks and the assembly here are written independently of
flightdeck_core.chatstream, so they test it rather than repeat it.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Route

from flightdeck.cli import compose
from flightdeck.contracts.cassette import Mode, Verdict
from flightdeck.contracts.ports import CassetteRef, FinalStatusLike, Suite, TrialKey
from flightdeck.gateway import serve_gateway
from flightdeck.providers import SimulatedProvider
from flightdeck.providers.http import EVENT_STREAM_HEADERS, JSON_HEADERS, response_frame
from flightdeck.redaction.fixtures import KNOWN_SECRETS
from flightdeck.runner.harness import Harness, make_workers
from flightdeck.runner.observe import usage_of
from flightdeck.runner.trial import branch_corpus
from flightdeck_core.types import Channel, Context, Direction, Era, Frame, FrameKind

REPO = Path(__file__).resolve().parents[4]
KEY = TrialKey(task="refunds-01", fault_plan="clean", seed=20261219, trial=0)
SECRET = KNOWN_SECRETS[0].secret

pytestmark = pytest.mark.slow


# ---------------------------------------------------------------- the streaming client


def events_of(raw: bytes) -> list[object]:
    """The data of each event; fails unless every event is ``data: <chunk>`` and the
    stream ends with ``data: [DONE]``."""
    text = raw.decode("utf-8")
    assert text.endswith("\n\n"), "the stream ends with a complete event"
    events = text[:-2].split("\n\n")
    assert events[-1] == "data: [DONE]"
    chunks: list[object] = []
    for event in events[:-1]:
        assert event.startswith("data: "), event
        chunk = json.loads(event[len("data: ") :])
        assert chunk["object"] == "chat.completion.chunk"
        assert isinstance(chunk["choices"], list)
        chunks.append(chunk)
    return chunks


def completion_of(chunks: list[Any]) -> dict[str, object]:  # Any: decoded JSON
    """The chat.completion an OpenAI-compatible client builds from the chunks."""
    content: str | None = None
    calls: dict[int, dict[str, Any]] = {}  # Any: decoded JSON
    finish, usage = None, None
    for chunk in chunks:
        usage = chunk.get("usage") or usage
        for choice in chunk["choices"]:
            delta = choice["delta"]
            if isinstance(delta.get("content"), str):
                content = (content or "") + delta["content"]
            for call in delta.get("tool_calls") or []:
                entry = calls.setdefault(call["index"], {"function": {"name": "", "arguments": ""}})
                entry.update({k: call[k] for k in ("id", "type") if k in call})
                for name in ("name", "arguments"):
                    entry["function"][name] += call.get("function", {}).get(name) or ""
            finish = choice.get("finish_reason") or finish
    message: dict[str, object] = {"role": "assistant", "content": content}
    if calls:
        message["tool_calls"] = [calls[index] for index in sorted(calls)]
    body: dict[str, object] = {"choices": [{"index": 0, "message": message, "finish_reason": finish}]}
    if usage is not None:
        body["usage"] = usage
    return body


@dataclass
class Wire:
    """What the agent's client received, per chat request, in order."""

    streams: list[bytes] = field(default_factory=list)
    errors: list[int] = field(default_factory=list)


class StreamingClient(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport, wire: Wire) -> None:
        self._inner = inner
        self._wire = wire

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("/chat/completions"):
            return await self._inner.handle_async_request(request)
        body = json.loads(await request.aread())
        body.update(stream=True, stream_options={"include_usage": True})
        headers = {k: v for k, v in request.headers.items() if k.lower() != "content-length"}
        response = await self._inner.handle_async_request(
            httpx.Request(request.method, request.url, headers=headers, json=body)
        )
        raw = await response.aread()
        if response.status_code != 200:
            # Errors (injected or not) are JSON, as a real provider sends them before a stream.
            assert response.headers["content-type"] == "application/json"
            self._wire.errors.append(response.status_code)
            return httpx.Response(response.status_code, headers=response.headers, content=raw)
        assert response.headers["content-type"].startswith("text/event-stream")
        self._wire.streams.append(raw)
        return httpx.Response(200, json=completion_of(events_of(raw)))


class StreamingSuite:
    """The configured suite, with the loop agent's model traffic streamed."""

    def __init__(self, inner: Suite, wire: Wire) -> None:
        self._inner = inner
        self._wire = wire

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)

    async def run_agent(
        self, agent: str, task_id: str, **kw: Any
    ) -> FinalStatusLike:  # Any: the suite's kwargs
        kw["http_transport"] = StreamingClient(kw["http_transport"], self._wire)
        return await self._inner.run_agent(agent, task_id, **kw)


# ---------------------------------------------------------------- set-up


def write_config(tmp_path: Path, extra: str = "") -> Path:
    project = tmp_path / "repo"
    project.mkdir(parents=True, exist_ok=True)
    text = (REPO / "flightdeck.toml").read_text()
    text = text.replace('fault_plans = "faultplans"', f'fault_plans = "{REPO / "faultplans"}"')
    text = text.replace(
        'salt_file = "~/.config/flightdeck/redaction-salt"', f'salt_file = "{tmp_path / "salt"}"'
    )
    config = project / "flightdeck.toml"
    config.write_text(text + extra)
    return config


@dataclass
class Rig:
    asm: compose.Assembly
    tmp: Path

    def harness(self, wire: Wire, name: str) -> Harness:
        suite = StreamingSuite(self.asm.suite, wire)
        workers = make_workers(1, self.tmp / name, self.asm.suite)
        return Harness(self.asm.runner_for(suite), workers, 1)  # type: ignore[arg-type]

    def ref(self, key: TrialKey = KEY) -> CassetteRef:
        return self.asm.factory.ref(key)


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    config = write_config(tmp_path)
    asm = compose.assemble(compose.Request(config_path=config, provider="simulated", workers=1))
    with asm.store:
        yield Rig(asm, tmp_path)


def model_steps(rig: Rig, ref: CassetteRef) -> list[Any]:  # Any: StepRecord
    return [step for step in rig.asm.cassettes.reader(ref).steps() if step.channel is Channel.MODEL]


def text(body: Any) -> str:  # Any: a cassette Body
    return str(body.text)


# ---------------------------------------------------------------- simulated model


async def test_record_and_strict_replay_serve_the_same_streams_without_a_model_call(rig: Rig) -> None:
    recording = Wire()
    recorded = await rig.harness(recording, "record").run_one(rig.asm.factory.spec("run-1", KEY, Mode.RECORD))
    assert recorded.outcome.verdict is Verdict.PASS, recorded.outcome
    assert recording.streams, "every model call was streamed"
    assert recorded.model_forwards == len(recording.streams)
    usage = [completion_of(events_of(raw))["usage"] for raw in recording.streams]
    prompt = sum(u["prompt_tokens"] for u in usage)  # type: ignore[index]
    completion = sum(u["completion_tokens"] for u in usage)  # type: ignore[index]
    assert (recorded.outcome.prompt_tokens, recorded.outcome.completion_tokens) == (prompt, completion)
    assert recorded.live_tokens == prompt + completion

    steps = model_steps(rig, rig.ref())
    assert [json.loads(text(step.request.body))["stream"] for step in steps] == [True] * len(steps)
    assert [text(step.response.body).encode() for step in steps] == recording.streams
    assert {step.response.headers for step in steps} == {(("content-type", "text/event-stream"),)}

    replaying = Wire()
    replayed = await rig.harness(replaying, "replay").run_one(rig.asm.factory.spec("run-2", KEY, Mode.REPLAY))
    assert replayed.matched
    assert replayed.outcome == recorded.outcome
    assert replayed.trajectory_hash == recorded.trajectory_hash
    assert (replayed.model_forwards, replayed.tool_forwards, replayed.live_tokens) == (0, 0, 0)
    assert replaying.streams == recording.streams, "replay serves the recorded bytes"


async def test_replay_then_live_reuses_a_streamed_recording(rig: Rig) -> None:
    await rig.harness(Wire(), "record").run_one(rig.asm.factory.spec("run-1", KEY, Mode.RECORD))
    replayed = await rig.harness(Wire(), "rtl").run_one(
        rig.asm.factory.spec("run-2", KEY, Mode.REPLAY_THEN_LIVE)
    )
    assert replayed.outcome.verdict is Verdict.PASS
    assert (replayed.model_forwards, replayed.live_tokens) == (0, 0)


async def test_stream_is_part_of_the_request_key(rig: Rig) -> None:
    """A recording made without streaming does not answer a streamed request: the first
    model call misses, so replay-then-live branches there and streams the rest live."""
    plain = await rig.asm.harness.run_one(rig.asm.factory.spec("run-1", KEY, Mode.RECORD))
    assert plain.outcome.verdict is Verdict.PASS
    strict = await rig.harness(Wire(), "strict").run_one(rig.asm.factory.spec("run-2", KEY, Mode.REPLAY))
    assert strict.outcome.verdict is Verdict.DIVERGED
    assert strict.model_forwards == 0

    wire = Wire()
    branched = await rig.harness(wire, "rtl").run_one(
        rig.asm.factory.spec("run-3", KEY, Mode.REPLAY_THEN_LIVE)
    )
    assert branched.outcome.verdict is Verdict.PASS
    assert branched.model_forwards == len(wire.streams) == plain.model_forwards
    branch = rig.asm.factory.in_corpus(branch_corpus(rig.asm.factory.corpus, rig.asm.factory.agent_id)).ref(
        KEY
    )
    assert all(
        step.response.headers == (("content-type", "text/event-stream"),) for step in model_steps(rig, branch)
    )


@pytest.mark.parametrize("plan", ["model-length_cutoff-30", "model-malformed_tool_call-30", "mixed-30"])
async def test_faults_on_streams_are_recorded_and_replayed(rig: Rig, plan: str) -> None:
    operator = {
        "model-length_cutoff-30": "length_cutoff",
        "model-malformed_tool_call-30": "malformed_tool_call",
    }
    faulted = 0
    for trial in range(6):
        key = TrialKey(task="refunds-01", fault_plan=plan, seed=20261219, trial=trial)
        wire = Wire()
        recorded = await rig.harness(wire, f"r{trial}").run_one(
            rig.asm.factory.spec("run-1", key, Mode.RECORD)
        )
        assert recorded.outcome.verdict in (Verdict.PASS, Verdict.FAIL), recorded.outcome
        for step in model_steps(rig, rig.ref(key)):
            ops = [fault.operator for fault in step.faults]
            if any(op in ("length_cutoff", "malformed_tool_call") for op in ops):
                faulted += 1
                events_of(text(step.response.body).encode())  # still a well-formed stream
            if plan in operator and ops:
                assert ops == [operator[plan]]
        replay = Wire()
        replayed = await rig.harness(replay, f"p{trial}").run_one(
            rig.asm.factory.spec("run-2", key, Mode.REPLAY)
        )
        assert replayed.matched, (key, replayed.outcome)
        assert replayed.model_forwards == 0
        assert replay.streams == wire.streams
        assert replay.errors == wire.errors
    assert faulted > 0, "the plan injected a post-commit fault into at least one stream"


# ---------------------------------------------------------------- OpenAI-compatible upstream


class Upstream:
    """An OpenAI-compatible server on loopback: the simulated model behind HTTP, its first
    text-free answer given a note holding a secret, streamed in 16-character pieces."""

    def __init__(self, suite: Suite, task: str) -> None:
        policy = suite.simulated_policy()
        self.requests: list[dict[str, Any]] = []  # Any: decoded JSON

        class Leaky:
            def respond(
                self,
                task_id: str,
                request: Mapping[str, object],
                draw: Callable[[str], float],
                competence: float,
            ) -> dict[str, object]:
                body = policy.respond(task_id, request, draw, competence)
                message = body["choices"][0]["message"]  # type: ignore[index]
                if message.get("content") is None:
                    message["content"] = f"checking with key {SECRET} now"
                return body

        self._model = SimulatedProvider(
            Leaky(),
            plan_hash="up",
            seed=1,
            subject="refunds",
            task=task,
            trial=0,
            competence=1.0,
            task_id=task,
        )
        self.app = Starlette(routes=[Route("/v1/chat/completions", self._chat, methods=["POST"])])

    async def _chat(self, request: Request) -> Response:
        body = await request.body()
        self.requests.append(json.loads(body))
        ctx = Context(
            channel=Channel.MODEL, era=Era.OPENAI_CHAT, run_id="up", task_id="t", trial_index=0,
            step_index=0, virtual_time_ms=0,
        )  # fmt: skip
        frame = Frame(
            channel=Channel.MODEL, direction=Direction.TO_UPSTREAM, kind=FrameKind.REQUEST, body=body
        )
        answer = await self._model.complete(ctx, frame)
        if answer.headers != (("content-type", "text/event-stream"),):
            return Response(answer.body, status_code=answer.status or 200, media_type="application/json")

        async def events() -> Any:  # Any: an async iterator of bytes
            for event in answer.body.split(b"\n\n")[:-1]:
                yield event + b"\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")


async def test_an_openai_compatible_upstream_streams_through_record_and_replay(tmp_path: Path) -> None:
    suite = compose.load_suite(compose.load_config(write_config(tmp_path / "plain")))
    upstream = Upstream(suite, KEY.task)
    running = await serve_gateway(upstream.app, 0)
    try:
        extra = (
            f'\n[providers.fakeup]\nkind = "openai"\nmodel = "simulated-v1"\n'
            f'base_url = "http://127.0.0.1:{running.port}/v1"\nconcurrency = 1\n'
        )
        asm = compose.assemble(compose.Request(config_path=write_config(tmp_path, extra), provider="fakeup"))
        with asm.store:
            rig = Rig(asm, tmp_path)
            recording = Wire()
            spec = asm.factory.spec("run-1", KEY, Mode.RECORD)
            recorded = await rig.harness(recording, "record").run_one(spec)
            calls = len(upstream.requests)
            replaying = Wire()
            replayed = await rig.harness(replaying, "replay").run_one(
                asm.factory.spec("run-2", KEY, Mode.REPLAY)
            )
            cassette = asm.cassettes.reader(rig.ref())
            stored = "".join(
                text(step.response.body) for step in cassette.steps() if step.response is not None
            )
    finally:
        await running.aclose()
    assert recorded.outcome.verdict is Verdict.PASS, recorded.outcome
    assert calls == recorded.model_forwards == len(recording.streams)
    assert all(request["stream"] is True for request in upstream.requests)
    # The secret was split across chunks upstream; the agent and the cassette see the placeholder.
    assert all(SECRET.encode() not in raw for raw in recording.streams)
    first = completion_of(events_of(recording.streams[0]))["choices"][0]["message"]  # type: ignore[index]
    assert first["content"].startswith("checking with key <redacted:")
    assert SECRET not in stored
    assert recorded.live_tokens > 0
    assert (recorded.outcome.prompt_tokens + recorded.outcome.completion_tokens) == recorded.live_tokens
    # Strict replay: no upstream call, no tokens, the same bytes.
    assert len(upstream.requests) == calls
    assert replayed.matched
    assert (replayed.model_forwards, replayed.live_tokens) == (0, 0)
    assert replaying.streams == recording.streams


# ---------------------------------------------------------------- token accounting


def test_usage_of_a_stream_is_read_from_its_usage_chunk() -> None:
    usage_chunk = (
        b'data: {"choices":[],"usage":{"prompt_tokens":4,"completion_tokens":6}}\n\ndata: [DONE]\n\n'
    )
    with_usage = response_frame(200, usage_chunk, EVENT_STREAM_HEADERS)
    without = response_frame(200, b'data: {"choices":[]}\n\ndata: [DONE]\n\n', EVENT_STREAM_HEADERS)
    # The same bytes without the event-stream content type are not a stream.
    mislabelled = response_frame(200, usage_chunk, JSON_HEADERS)
    assert [usage_of(frame) for frame in (with_usage, without, mislabelled)] == [(4, 6), (0, 0), (0, 0)]
