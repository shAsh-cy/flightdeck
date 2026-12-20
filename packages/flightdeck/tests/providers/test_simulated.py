"""SimulatedProvider: seeded draws, turn counting and the response Frame."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping

import msgspec

from flightdeck.canonical.seeds import uniform
from flightdeck.providers import SimulatedProvider
from flightdeck_core.chatstream import assemble, parse_stream, stream_usage
from flightdeck_core.types import Channel, Context, Direction, Era, Frame, FrameKind

COORDS = {"plan_hash": "ph", "seed": 7, "subject": "refunds", "task": "refunds-01", "trial": 2}


class RecordingPolicy:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Mapping[str, object], dict[str, float], float]] = []

    def respond(
        self, task_id: str, request: Mapping[str, object], draw: Callable[[str], float], competence: float
    ) -> dict[str, object]:
        draws = {purpose: draw(purpose) for purpose in ("action", "mistake")}
        self.calls.append((task_id, request, draws, competence))
        return {"id": "chatcmpl-1", "object": "chat.completion", "choices": [], "draw": draws["action"]}


def ctx(occurrence: int = 0) -> Context:
    return Context(
        channel=Channel.MODEL,
        era=Era.OPENAI_CHAT,
        run_id="run",
        task_id="refunds-01",
        trial_index=2,
        step_index=4,
        virtual_time_ms=0,
        request_key="k",
        occurrence=occurrence,
    )


def request(body: object) -> Frame:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    return Frame(
        channel=Channel.MODEL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.REQUEST,
        body=raw,
        method="POST /v1/chat/completions",
    )


def provider(policy: RecordingPolicy) -> SimulatedProvider:
    return SimulatedProvider(policy, competence=0.8, task_id="refunds-01", **COORDS)


CONVERSATION = {
    "model": "simulated-v1",
    "messages": [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "u"},
        {"role": "assistant", "content": None, "tool_calls": []},
        {"role": "tool", "content": "{}"},
        {"role": "assistant", "content": "x"},
        "not a message",
    ],
}


async def test_policy_gets_the_request_and_seeded_draws() -> None:
    policy = RecordingPolicy()
    response = await provider(policy).complete(ctx(occurrence=1), request(CONVERSATION))
    task_id, seen, draws, competence = policy.calls[0]
    assert (task_id, seen, competence) == ("refunds-01", CONVERSATION, 0.8)
    expected = uniform("ph", 7, "refunds", "refunds-01", 2, "model", 2, 1, "action")
    assert draws["action"] == expected
    assert draws["mistake"] == uniform("ph", 7, "refunds", "refunds-01", 2, "model", 2, 1, "mistake")
    assert response.status == 200
    assert response.kind is FrameKind.RESPONSE
    assert response.direction is Direction.TO_CLIENT
    assert response.channel is Channel.MODEL
    assert response.headers == (("content-type", "application/json"),)
    assert msgspec.json.decode(response.body)["draw"] == expected


async def test_same_coordinates_give_the_same_bytes_and_a_retry_gets_new_draws() -> None:
    first = await provider(RecordingPolicy()).complete(ctx(), request(CONVERSATION))
    again = await provider(RecordingPolicy()).complete(ctx(), request(CONVERSATION))
    retry = await provider(RecordingPolicy()).complete(ctx(occurrence=1), request(CONVERSATION))
    assert first.body == again.body
    assert first.body != retry.body


async def test_turn_index_is_zero_without_a_message_list() -> None:
    policy = RecordingPolicy()
    await provider(policy).complete(ctx(), request({"messages": "nope"}))
    assert policy.calls[0][2]["action"] == uniform(
        "ph", 7, "refunds", "refunds-01", 2, "model", 0, 0, "action"
    )


async def test_body_that_is_not_a_json_object_gets_a_400() -> None:
    policy = RecordingPolicy()
    for body in (b"{not json", b"[1, 2]"):
        response = await provider(policy).complete(ctx(), request(body))
        assert response.status == 400
        assert msgspec.json.decode(response.body)["error"]["code"] == "invalid_json"
    assert policy.calls == []


async def test_name_and_close() -> None:
    sim = provider(RecordingPolicy())
    assert sim.name == "simulated"
    await sim.aclose()


class CompletionPolicy:
    def respond(
        self, task_id: str, request: Mapping[str, object], draw: Callable[[str], float], competence: float
    ) -> dict[str, object]:
        message = {"role": "assistant", "content": "the refund is done", "tool_calls": None}
        return {
            "id": "chatcmpl-2",
            "object": "chat.completion",
            "created": 0,
            "model": "simulated-v1",
            "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
        }


def simulated() -> SimulatedProvider:
    return SimulatedProvider(CompletionPolicy(), competence=0.8, task_id="refunds-01", **COORDS)


async def test_a_streaming_request_gets_the_completion_as_an_event_stream() -> None:
    body = {
        "model": "simulated-v1",
        "messages": [],
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    response = await simulated().complete(ctx(), request(body))
    assert response.status == 200
    assert response.headers == (("content-type", "text/event-stream"),)
    assert response.body.endswith(b"data: [DONE]\n\n")
    events = parse_stream(response.body)
    assembled = assemble(events)
    assert assembled["choices"][0]["message"]["content"] == "the refund is done"  # type: ignore[index]
    assert stream_usage(events) == (3, 2)
    again = await simulated().complete(ctx(), request(body))
    assert again.body == response.body


async def test_a_stream_without_include_usage_has_no_usage_chunk() -> None:
    response = await simulated().complete(ctx(), request({"messages": [], "stream": True}))
    assert stream_usage(parse_stream(response.body)) is None
    plain = await simulated().complete(ctx(), request({"messages": [], "stream": "yes"}))
    assert plain.headers == (("content-type", "application/json"),)
