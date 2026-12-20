"""Runs every conformance fixture in contracts/fixtures against flightdeck-core.

Formats are in docs/contracts/interceptor.md section 4. Besides the expected
fields, every pipeline fixture is checked for properties the format cannot
express: no stage and no context factory sees an unredacted secret, upstream
receives the original request object, stages after the deciding one are never
consulted, and an untouched response reaches the client as the same object.

Pipeline fixtures assume one redactor: it replaces the bytes ``sk-test-secret``
with ``<redacted:fixture>`` and returns the same frame when they are absent.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from flightdeck_core.framing import classify
from flightdeck_core.pipeline import Pipeline
from flightdeck_core.sse import SseDecoder
from flightdeck_core.types import FORWARD, Channel, Decision, Direction, Fail, InjectedFault, Respond

FIXTURES = Path(__file__).resolve().parents[3] / "contracts" / "fixtures"


def _lines(name: str) -> list[dict[str, Any]]:
    text = (FIXTURES / name).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _input_bytes(fixture: dict[str, Any]) -> bytes:
    if "input_b64" in fixture:
        return base64.b64decode(fixture["input_b64"])
    return str(fixture["input_text"]).encode()


@pytest.mark.parametrize("fixture", _lines("framing.jsonl"), ids=lambda f: str(f["name"]))
def test_conformance_framing(fixture: dict[str, Any]) -> None:
    info = classify(_input_bytes(fixture))
    actual = {"kind": info.kind.value, "method": info.method, "id": info.id, "era_hint": info.era_hint}
    assert actual == fixture["expected"]
    # JSON distinguishes 1 from 1.0 and from true; so must the id.
    assert type(info.id) is type(fixture["expected"]["id"])


def test_conformance_fixture_counts() -> None:
    assert len(_lines("framing.jsonl")) >= 18
    assert len(_lines("pipeline.jsonl")) >= 12
    assert len(_lines("sse.jsonl")) >= 12


def _stream_bytes(fixture: dict[str, Any]) -> bytes:
    if "stream_b64" in fixture:
        return base64.b64decode(fixture["stream_b64"])
    return str(fixture["stream_text"]).encode()


@pytest.mark.parametrize("fixture", _lines("sse.jsonl"), ids=lambda f: str(f["name"]))
@pytest.mark.parametrize("chunk", [1, 3, 1 << 20], ids=["bytewise", "small", "whole"])
def test_conformance_sse(fixture: dict[str, Any], chunk: int) -> None:
    stream = _stream_bytes(fixture)
    decoder = SseDecoder(1 << 20)
    events = [event for i in range(0, len(stream), chunk) for event in decoder.feed(stream[i : i + chunk])]
    events += decoder.finish()
    expected = [(item["event"], str(item["data_text"]).encode()) for item in fixture["expected"]]
    assert [(event.event, event.data) for event in events] == expected


def _decision(spec: Any, kit: SimpleNamespace) -> Decision:
    if spec == "forward":
        return FORWARD
    if "respond_text" in spec:
        return Respond(kit.tool_frame(spec["respond_text"], Direction.TO_CLIENT))
    return Fail(InjectedFault(operator=spec["fail"], channel=Channel.TOOL, target="add"))


def _transform(spec: Any, kit: SimpleNamespace) -> Any:
    if spec == "identity":
        return None
    replacement = kit.tool_frame(spec["replace_text"], Direction.TO_CLIENT)
    return lambda _response: replacement


def _build(fixture: dict[str, Any], kit: SimpleNamespace) -> SimpleNamespace:
    log: list[tuple[str, str]] = []
    stages = [
        kit.ScriptedStage(s["slot"], log, _decision(s["on_request"], kit), _transform(s["on_response"], kit))
        for s in fixture["stages"]
    ]
    upstream_text = fixture["upstream_response_text"]
    upstream_frame = None if upstream_text is None else kit.tool_frame(upstream_text, Direction.TO_CLIENT)
    upstream = kit.ScriptedUpstream(upstream_frame)
    pipeline = Pipeline([(s.name, s) for s in stages], kit.TokenRedactor(), upstream, kit.ErrorRenderer())
    return SimpleNamespace(log=log, stages=stages, upstream=upstream, pipeline=pipeline)


def _decided_by(stages: list[Any]) -> tuple[str, str | None]:
    for stage in stages:
        if isinstance(stage.decision, Respond):
            return "respond", stage.name
        if isinstance(stage.decision, Fail):
            return "fail", stage.name
    return "forward", None


def _text(frame: Any) -> str | None:
    return None if frame is None else frame.body.decode()


@pytest.mark.parametrize("fixture", _lines("pipeline.jsonl"), ids=lambda f: str(f["name"]))
async def test_conformance_pipeline(fixture: dict[str, Any], kit: SimpleNamespace) -> None:
    run = _build(fixture, kit)
    request = kit.tool_frame(fixture["request_text"])
    contexts = kit.ContextRecorder()
    response = await run.pipeline.exchange(request, contexts)
    expected = fixture["expected"]

    decision, decided_by = _decided_by(run.stages)
    consulted = [name for kind, name in run.log if kind == "request"]
    forwarded = run.upstream.received[0] if run.upstream.received else None
    assert decision == expected["decision"]
    assert decided_by == expected["decided_by"]
    assert _text(forwarded) == expected["forwarded_text"]
    assert _text(response) == expected["client_text"]
    assert [name for kind, name in run.log if kind == "response"] == expected["on_response_order"]

    names = [stage.name for stage in run.stages]
    assert consulted == (names if decided_by is None else names[: names.index(decided_by) + 1])
    assert forwarded is None or forwarded is request
    seen = [*contexts.seen, *(frame for stage in run.stages for frame in stage.requests)]
    assert all(kit.SECRET not in frame.body for frame in seen)
    untouched = run.upstream.response is not None and kit.SECRET not in run.upstream.response.body
    if decision == "forward" and untouched and fixture["upstream_response_text"] == expected["client_text"]:
        assert response is run.upstream.response
