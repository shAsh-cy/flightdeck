"""Normalisation rule sets: what each rule removes, what no rule may remove."""

from __future__ import annotations

import base64
import json
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from flightdeck.canonical.hashing import request_key
from flightdeck.cassette import NORMALISATION_RULES, key_for, key_of, normalise
from flightdeck.cassette.normalise import NORM_MODEL_V1, NORM_TOOL_V1, RULE_SETS, decode_body
from flightdeck_core.types import Channel, Direction, Frame, FrameKind

CHAT = "POST /v1/chat/completions"


def tool(body: dict[str, Any], kind: FrameKind = FrameKind.REQUEST) -> Frame:
    return Frame(
        channel=Channel.TOOL,
        direction=Direction.TO_UPSTREAM,
        kind=kind,
        body=json.dumps(body).encode(),
        method=body.get("method"),
    )


def model(body: dict[str, Any], method: str = CHAT) -> Frame:
    return Frame(
        channel=Channel.MODEL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.REQUEST,
        body=json.dumps(body).encode(),
        method=method,
    )


CALL = {
    "jsonrpc": "2.0",
    "id": 7,
    "method": "tools/call",
    "params": {
        "name": "issue_refund",
        "arguments": {"order_id": "o-1", "amount_minor": 500},
        "_meta": {
            "progressToken": 99,
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {"name": "loop", "version": "1.2.3"},
        },
    },
}
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 0,
    "method": "initialize",
    "params": {"protocolVersion": "2025-11-25", "clientInfo": {"name": "loop", "version": "1.2.3"}},
}
CHAT_BODY = {
    "model": "sim-1",
    "messages": [{"role": "user", "content": "refund order o-1"}],
    "tools": [{"type": "function", "function": {"name": "issue_refund", "parameters": {"type": "object"}}}],
    "temperature": 0.2,
    "seed": 11,
    "user": "u-42",
    "metadata": {"run": "r1"},
}


def with_change(body: dict[str, Any], path: tuple[str, ...], value: object) -> dict[str, Any]:
    copy = json.loads(json.dumps(body))
    target = copy
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = value
    return copy


def test_rule_set_ids_are_versioned_and_published() -> None:
    assert NORM_TOOL_V1.id == "norm-tool-v1"
    assert NORM_MODEL_V1.id == "norm-model-v1"
    assert NORMALISATION_RULES == "norm-tool-v1+norm-model-v1"
    assert dict(RULE_SETS) == {Channel.TOOL: NORM_TOOL_V1, Channel.MODEL: NORM_MODEL_V1}


# ---------------------------------------------------------------- what each rule removes


def test_tool_rule_drops_the_jsonrpc_id() -> None:
    assert "id" not in normalise(Channel.TOOL, tool(CALL))  # type: ignore[operator]
    assert key_for(Channel.TOOL, tool(CALL)) == key_for(Channel.TOOL, tool(with_change(CALL, ("id",), "x")))


def test_tool_rule_drops_the_meta_client_version() -> None:
    meta_path = ("params", "_meta", "io.modelcontextprotocol/clientInfo", "version")
    changed = tool(with_change(CALL, meta_path, "9.9.9"))
    assert key_for(Channel.TOOL, changed) == key_for(Channel.TOOL, tool(CALL))
    value = normalise(Channel.TOOL, tool(CALL))
    assert value["params"]["_meta"]["io.modelcontextprotocol/clientInfo"] == {"name": "loop"}  # type: ignore[index]


def test_tool_rule_drops_the_progress_token() -> None:
    changed = tool(with_change(CALL, ("params", "_meta", "progressToken"), "other"))
    assert key_for(Channel.TOOL, changed) == key_for(Channel.TOOL, tool(CALL))


def test_tool_rule_drops_the_client_version_on_initialize() -> None:
    changed = tool(with_change(INITIALIZE, ("params", "clientInfo", "version"), "2.0"))
    assert key_for(Channel.TOOL, changed) == key_for(Channel.TOOL, tool(INITIALIZE))
    assert normalise(Channel.TOOL, tool(INITIALIZE))["params"]["clientInfo"] == {"name": "loop"}  # type: ignore[index]


def test_model_rules_drop_user_and_metadata() -> None:
    value = normalise(Channel.MODEL, model(CHAT_BODY))
    assert set(value["body"]) == {"model", "messages", "tools", "temperature", "seed"}  # type: ignore[index]
    other = model({**CHAT_BODY, "user": "u-7", "metadata": {"run": "r2"}})
    assert key_for(Channel.MODEL, other) == key_for(Channel.MODEL, model(CHAT_BODY))


# ---------------------------------------------------------------- what no rule may remove


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("params", "clientInfo", "name"), "other-client"),
        (("params", "protocolVersion"), "2025-06-18"),
    ],
)
def test_initialize_keeps_everything_but_the_client_version(path: tuple[str, ...], value: object) -> None:
    assert key_for(Channel.TOOL, tool(with_change(INITIALIZE, path, value))) != key_for(
        Channel.TOOL, tool(INITIALIZE)
    )


def test_client_version_outside_initialize_is_kept() -> None:
    call = with_change(CALL, ("params", "clientInfo"), {"name": "loop", "version": "1"})
    changed = with_change(call, ("params", "clientInfo", "version"), "2")
    assert key_for(Channel.TOOL, tool(changed)) != key_for(Channel.TOOL, tool(call))


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("method",), "tools/list"),
        (("params", "name"), "lookup_order"),
        (("params", "arguments", "amount_minor"), 501),
        (("params", "arguments", "order_id"), "o-2"),
        (("params", "_meta", "io.modelcontextprotocol/protocolVersion"), "2025-11-25"),
        (("params", "_meta", "io.modelcontextprotocol/clientInfo", "name"), "other"),
        (("params", "_meta", "other"), 1),
        (("params", "id"), 7),
    ],
)
def test_tool_rules_keep_method_name_arguments_and_other_meta(path: tuple[str, ...], value: object) -> None:
    assert key_for(Channel.TOOL, tool(with_change(CALL, path, value))) != key_for(Channel.TOOL, tool(CALL))


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("model",), "sim-2"),
        (("temperature",), 0.3),
        (("seed",), 12),
        (("messages", 0, "content"), "refund order o-2"),
        (("tools", 0, "function", "parameters", "type"), "array"),
        (("tools", 0, "function", "name"), "lookup"),
        (("stream",), True),
        (("stream_options",), {"include_usage": True}),
    ],
)
def test_model_rules_keep_content_model_temperature_seed_and_tools(
    path: tuple[str | int, ...], value: object
) -> None:
    changed = json.loads(json.dumps(CHAT_BODY))
    target = changed
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = value
    assert key_for(Channel.MODEL, model(changed)) != key_for(Channel.MODEL, model(CHAT_BODY))


def test_model_key_includes_the_http_method_and_path() -> None:
    value = normalise(Channel.MODEL, model(CHAT_BODY))
    assert value["method"] == CHAT  # type: ignore[index]
    assert key_for(Channel.MODEL, model(CHAT_BODY, "POST /v1/completions")) != key_for(
        Channel.MODEL, model(CHAT_BODY)
    )


def test_nested_user_and_metadata_inside_messages_are_kept() -> None:
    body = {**CHAT_BODY, "messages": [{"role": "user", "content": "x", "metadata": 1}]}
    value = normalise(Channel.MODEL, model(body))
    assert value["body"]["messages"][0]["metadata"] == 1  # type: ignore[index]


def test_invalid_json_is_hashed_as_raw_bytes() -> None:
    frame = Frame(
        channel=Channel.TOOL, direction=Direction.TO_UPSTREAM, kind=FrameKind.UNKNOWN, body=b"\xff{"
    )
    assert normalise(Channel.TOOL, frame) == {"raw_b64": base64.b64encode(b"\xff{").decode()}
    assert decode_body(b"[" * 100_000) == {"raw_b64": base64.b64encode(b"[" * 100_000).decode()}


def test_non_object_bodies_are_hashed_unchanged() -> None:
    frame = tool({"x": 1})
    batch = Frame(
        channel=Channel.TOOL, direction=Direction.TO_UPSTREAM, kind=FrameKind.UNKNOWN, body=b"[1,2]"
    )
    assert normalise(Channel.TOOL, batch) == [1, 2]
    assert normalise(Channel.TOOL, frame) == {"x": 1}


def test_normalise_never_mutates_its_input_value() -> None:
    value = json.loads(json.dumps(CALL))
    before = json.dumps(value)
    NORM_TOOL_V1.apply(value)
    assert json.dumps(value) == before


def test_apply_returns_the_same_object_when_no_rule_applies() -> None:
    value = {"method": "tools/list", "params": {}}
    assert NORM_TOOL_V1.apply(value) is value


def test_key_for_is_request_key_of_the_normalised_value() -> None:
    frame = tool(CALL)
    assert key_for(Channel.TOOL, frame) == request_key(Channel.TOOL, normalise(Channel.TOOL, frame))
    assert key_for(Channel.TOOL, frame) != key_for(Channel.MODEL, frame)


def test_key_of_is_empty_for_frames_without_a_key() -> None:
    notification = tool({"jsonrpc": "2.0", "method": "notifications/initialized"}, FrameKind.NOTIFICATION)
    unknown = tool({"x": 1}, FrameKind.UNKNOWN)
    assert key_of(Channel.TOOL, notification) == key_for(Channel.TOOL, notification)
    assert key_of(Channel.TOOL, unknown) == ""


# ---------------------------------------------------------------- properties

json_scalars = st.none() | st.booleans() | st.integers() | st.text(max_size=8)
json_values = st.recursive(
    json_scalars,
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=6), inner, max_size=3),
    max_leaves=12,
)
methods = st.sampled_from(["initialize", "tools/call", "tools/list", "notifications/progress"])
removable = st.fixed_dictionaries(
    {},
    optional={
        "id": json_scalars,
        "params": st.fixed_dictionaries(
            {"arguments": json_values},
            optional={
                "clientInfo": st.fixed_dictionaries(
                    {"name": st.text(max_size=4), "version": st.text(max_size=4)}
                ),
                "_meta": st.fixed_dictionaries(
                    {},
                    optional={
                        "progressToken": json_scalars,
                        "io.modelcontextprotocol/clientInfo": st.fixed_dictionaries(
                            {"version": st.text(max_size=4)}
                        ),
                    },
                ),
            },
        ),
    },
)
tool_bodies = st.builds(lambda method, rest: {"method": method, **rest}, methods, removable)
model_bodies = st.fixed_dictionaries(
    {"model": st.text(max_size=5), "messages": json_values},
    optional={"user": st.text(max_size=5), "metadata": json_values},
)


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(tool_bodies)
def test_tool_normalisation_is_idempotent(body: dict[str, Any]) -> None:
    once = normalise(Channel.TOOL, tool(body))
    assert normalise(Channel.TOOL, tool(once)) == once  # type: ignore[arg-type]
    assert NORM_TOOL_V1.apply(once) == once


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(model_bodies)
def test_model_normalisation_is_idempotent(body: dict[str, Any]) -> None:
    once = normalise(Channel.MODEL, model(body))
    again = normalise(Channel.MODEL, model(once["body"]))  # type: ignore[index]
    assert again == once


def _leaf_paths(value: object, prefix: tuple[str | int, ...] = ()) -> list[tuple[str | int, ...]]:
    if isinstance(value, dict):
        return [p for k, v in value.items() for p in _leaf_paths(v, (*prefix, k))] or [prefix]
    if isinstance(value, list):
        return [p for i, v in enumerate(value) for p in _leaf_paths(v, (*prefix, i))] or [prefix]
    return [prefix]


def _replace(value: Any, path: tuple[str | int, ...], new: object) -> Any:
    if not path:
        return new
    copy = json.loads(json.dumps(value))
    target = copy
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = new
    return copy


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.sampled_from([Channel.TOOL, Channel.MODEL]), tool_bodies | model_bodies, st.data())
def test_changing_any_kept_field_changes_the_key(
    channel: Channel, body: dict[str, Any], data: st.DataObject
) -> None:
    frame = tool(body) if channel is Channel.TOOL else model(body)
    kept = normalise(channel, frame)
    payload = kept if channel is Channel.TOOL else kept["body"]  # type: ignore[index]
    path = data.draw(st.sampled_from(_leaf_paths(payload)))
    old = payload
    for part in path:
        old = old[part]
    # A scalar cannot smuggle in a member a rule would remove, so the only
    # thing that changes is the kept field itself.
    new = data.draw(json_scalars.filter(lambda v: json.dumps(v) != json.dumps(old)))
    changed = _replace(payload, path, new)
    changed_frame = tool(changed) if channel is Channel.TOOL else model(changed)
    assert key_for(channel, changed_frame) != key_for(channel, frame)
