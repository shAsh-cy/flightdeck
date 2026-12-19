"""Pipeline behaviour not expressible in the conformance fixtures."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from flightdeck_core.errors import PipelineConfigError
from flightdeck_core.pipeline import STAGE_SLOTS, NoopPolicyStage, Pipeline
from flightdeck_core.types import (
    FORWARD,
    Channel,
    Direction,
    Exchanger,
    Fail,
    InjectedFault,
    Interceptor,
    Respond,
)

REQUEST = '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"token":"sk-test-secret"}}'
RESPONSE = '{"jsonrpc":"2.0","id":1,"result":{"echo":"sk-test-secret"}}'


class StageError(RuntimeError):
    pass


class RaisingStage:
    async def on_request(self, ctx: object, frame: object) -> object:
        raise StageError("on_request")

    async def on_response(self, ctx: object, request: object, response: object) -> object:
        raise StageError("on_response")


def _pipeline(kit: SimpleNamespace, stages: list, response: str | None = RESPONSE, redactor=None) -> tuple:
    frame = None if response is None else kit.tool_frame(response, Direction.TO_CLIENT)
    upstream = kit.ScriptedUpstream(frame)
    pipeline = Pipeline(stages, redactor or kit.TokenRedactor(), upstream, kit.ErrorRenderer())
    return pipeline, upstream


def test_stage_slots_exclude_redaction() -> None:
    assert STAGE_SLOTS == ("policy", "cassette", "faults")


@pytest.mark.parametrize(
    ("slots", "message"),
    [
        (["cassette"], "policy slot must be filled"),
        ([], "policy slot must be filled"),
        (["redaction", "policy"], "unknown stage slots"),
        (["policy", "replay"], "unknown stage slots"),
        (["policy", "faults", "cassette"], "distinct and in the order"),
        (["policy", "policy"], "distinct and in the order"),
    ],
)
def test_slot_validation(kit: SimpleNamespace, slots: list[str], message: str) -> None:
    with pytest.raises(PipelineConfigError, match=message):
        _pipeline(kit, [(slot, NoopPolicyStage()) for slot in slots])


def test_pipeline_config_error_is_a_value_error() -> None:
    assert issubclass(PipelineConfigError, ValueError)


async def test_noop_policy_stage_forwards_and_returns_the_same_response(kit: SimpleNamespace) -> None:
    stage = NoopPolicyStage()
    assert isinstance(stage, Interceptor)
    request = kit.tool_frame(REQUEST)
    response = kit.tool_frame(RESPONSE, Direction.TO_CLIENT)
    assert await stage.on_request(kit.context(), request) is FORWARD
    assert await stage.on_response(kit.context(), request, response) is response


async def test_pipeline_is_an_exchanger_and_preserves_identity(kit: SimpleNamespace) -> None:
    pipeline, upstream = _pipeline(
        kit, [("policy", NoopPolicyStage()), ("faults", NoopPolicyStage())], redactor=kit.IdentityRedactor()
    )
    assert isinstance(pipeline, Exchanger)
    request = kit.tool_frame(REQUEST)
    response = await pipeline.exchange(request, kit.ContextRecorder())
    assert upstream.received == [request]
    assert upstream.received[0] is request
    assert response is upstream.response


async def test_redaction_views(kit: SimpleNamespace) -> None:
    log: list[tuple[str, str]] = []
    policy = kit.ScriptedStage("policy", log)
    pipeline, upstream = _pipeline(kit, [("policy", policy)])
    contexts = kit.ContextRecorder()
    request = kit.tool_frame(REQUEST)
    response = await pipeline.exchange(request, contexts)
    assert upstream.received[0] is request
    assert kit.SECRET not in contexts.seen[0].body
    assert all(kit.SECRET not in frame.body for frame in policy.requests)
    assert policy.requests[0] is contexts.seen[0]
    assert response is not None
    assert response.body == RESPONSE.encode().replace(kit.SECRET, kit.PLACEHOLDER)


async def test_stages_see_the_redacted_response(kit: SimpleNamespace) -> None:
    seen = []

    def capture(frame):
        seen.append(frame)
        return frame

    stage = kit.ScriptedStage("policy", [], transform=capture)
    pipeline, _ = _pipeline(kit, [("policy", stage)])
    await pipeline.exchange(kit.tool_frame(REQUEST), kit.ContextRecorder())
    assert kit.SECRET not in seen[0].body


async def test_renderer_receives_the_redacted_request_and_fault(kit: SimpleNamespace) -> None:
    calls = []

    class Renderer:
        def render(self, ctx, request, fault):
            calls.append((ctx.step_index, request, fault))
            return kit.tool_frame(
                '{"jsonrpc":"2.0","id":1,"error":{"code":1,"message":"x"}}', Direction.TO_CLIENT
            )

    fault = InjectedFault(operator="rate_limit", channel=Channel.TOOL, target="t")
    stage = kit.ScriptedStage("faults", [], Fail(fault))
    pipeline = Pipeline(
        [("policy", NoopPolicyStage()), ("faults", stage)],
        kit.TokenRedactor(),
        kit.ScriptedUpstream(None),
        Renderer(),
    )
    response = await pipeline.exchange(kit.tool_frame(REQUEST), kit.ContextRecorder())
    assert response is not None
    assert response.kind.value == "response"
    (step, request, seen_fault) = calls[0]
    assert step == 0
    assert seen_fault is fault
    assert kit.SECRET not in request.body


async def test_respond_to_a_notification_is_returned(kit: SimpleNamespace) -> None:
    answer = kit.tool_frame('{"jsonrpc":"2.0","id":null,"result":{}}', Direction.TO_CLIENT)
    stage = kit.ScriptedStage("policy", [], Respond(answer))
    pipeline, upstream = _pipeline(kit, [("policy", stage)], response=None)
    response = await pipeline.exchange(
        kit.tool_frame('{"jsonrpc":"2.0","method":"notifications/x"}'), kit.ContextRecorder()
    )
    assert response is answer
    assert upstream.received == []


async def test_stage_exceptions_end_the_exchange(kit: SimpleNamespace) -> None:
    pipeline, upstream = _pipeline(kit, [("policy", RaisingStage())])
    with pytest.raises(StageError, match="on_request"):
        await pipeline.exchange(kit.tool_frame(REQUEST), kit.ContextRecorder())
    assert upstream.received == []


async def test_on_response_exceptions_propagate(kit: SimpleNamespace) -> None:
    raising = RaisingStage()
    raising.on_request = NoopPolicyStage().on_request  # type: ignore[method-assign]
    pipeline, _ = _pipeline(kit, [("policy", raising)])
    with pytest.raises(StageError, match="on_response"):
        await pipeline.exchange(kit.tool_frame(REQUEST), kit.ContextRecorder())


async def test_upstream_exceptions_propagate(kit: SimpleNamespace) -> None:
    class Down:
        async def forward(self, ctx, request):
            raise ConnectionError("down")

    pipeline = Pipeline([("policy", NoopPolicyStage())], kit.IdentityRedactor(), Down(), kit.ErrorRenderer())
    with pytest.raises(ConnectionError):
        await pipeline.exchange(kit.tool_frame(REQUEST), kit.ContextRecorder())


async def test_context_is_built_once_per_exchange_in_request_order(kit: SimpleNamespace) -> None:
    pipeline, _ = _pipeline(kit, [("policy", NoopPolicyStage())])
    contexts = kit.ContextRecorder()
    for message_id in range(3):
        await pipeline.exchange(kit.tool_frame(REQUEST.replace('"id":1', f'"id":{message_id}')), contexts)
    assert [frame.body.split(b",")[1] for frame in contexts.seen] == [b'"id":0', b'"id":1', b'"id":2']
