"""Step records to TrajectoryView."""

from __future__ import annotations

import base64
import dataclasses
import json

import pytest

from flightdeck.contracts.cassette import Body
from flightdeck.contracts.results import FaultMark, StepKind, StepStatus
from flightdeck.report.cassettes import CassetteReadError, body_text, read_cassette, read_manifest, read_steps
from flightdeck.report.text import escape, shorten
from flightdeck.report.views import trajectory
from flightdeck_core.chatstream import completion_stream
from flightdeck_core.types import Channel, FrameKind


def _load(fx, steps):
    return trajectory(read_cassette(fx.write(steps)))


def test_tool_call_view(fx) -> None:
    traj = _load(
        fx, [fx.tool("lookup_order", {"order_id": "A-1"}, {"order_id": "A-1", "captured_minor": 1250})]
    )
    step = traj.steps[0].view
    assert step.kind is StepKind.TOOL_CALL
    assert step.title == "lookup_order"
    assert step.request_text == "order_id = A-1"
    assert step.response_text == '{"captured_minor":1250,"order_id":"A-1"}'
    assert step.status is StepStatus.OK
    assert len(step.key) == 12
    assert traj.steps[0].arguments == {"order_id": "A-1"}


def test_tool_errors_and_business_errors(fx) -> None:
    traj = _load(
        fx,
        [
            fx.tool("issue_refund", {"order_id": "A-1"}, error=(-32001, "request timed out")),
            fx.tool("issue_refund", {"order_id": "A-2"}, tool_error="amount exceeds captured amount"),
        ],
    )
    first, second = (s.view for s in traj.steps)
    assert first.response_text == "error -32001: request timed out"
    assert first.status is StepStatus.ERROR
    assert second.response_text == "tool error: amount exceeds captured amount"
    assert second.status is StepStatus.ERROR


def test_fault_marks_and_fault_status(fx) -> None:
    mark = fx.fault("drop_cursor", "search_products", mode="repeat")
    traj = _load(fx, [fx.tool("search_products", {"query": "x"}, {"items": []}, faults=(mark,))])
    view = traj.steps[0].view
    assert view.status is StepStatus.FAULT
    assert view.faults == (
        FaultMark(
            operator="drop_cursor", channel="tool", target="search_products", params_text='{"mode":"repeat"}'
        ),
    )


def test_model_call_with_tool_calls_and_usage(fx) -> None:
    step = fx.model("go", [fx.call("issue_refund", {"order_id": "A-1", "amount": "12.50"})], usage=(100, 20))
    traj = _load(fx, [step])
    view = traj.steps[0].view
    assert view.kind is StepKind.MODEL_CALL
    assert view.title == "model"
    assert view.request_text == "2 messages; last user: go"
    assert view.response_text == "issue_refund(amount = 12.50, order_id = A-1)"
    assert traj.tokens() == 120


def test_model_final_status_and_content(fx) -> None:
    traj = _load(
        fx, [fx.final("c", "done", "Refunded 12.50"), fx.model("d", content="thinking", finish="length")]
    )
    assert traj.steps[0].view.response_text == "final_status(done): Refunded 12.50"
    assert traj.steps[0].final is not None
    assert traj.steps[0].final.summary == "Refunded 12.50"
    assert traj.steps[1].view.response_text == "thinking (finish_reason length)"


def test_model_http_error_and_invalid_bodies(fx) -> None:
    traj = _load(
        fx,
        [
            fx.model("a", status=504),
            fx.model("b", raw_response="{not json"),
            fx.model("c", [{"function": {"name": "issue_refund", "arguments": '{"order_id": "A'}}]),
        ],
    )
    views = [s.view for s in traj.steps]
    assert views[0].response_text == "HTTP 504: upstream said no"
    assert views[0].status is StepStatus.ERROR
    assert views[1].response_text == "invalid JSON: {not json"
    assert views[2].response_text.startswith("issue_refund(invalid arguments:")
    assert views[2].status is StepStatus.ERROR


def test_a_streamed_model_call_is_read_from_its_chunks(fx) -> None:
    plain = fx.model("go", [fx.call("issue_refund", {"order_id": "A-1"})], usage=(100, 20))
    completion = json.loads(plain.response)
    stream = completion_stream(completion, include_usage=True, piece_chars=4).decode()
    streamed = dataclasses.replace(plain, response=stream, headers=(("content-type", "text/event-stream"),))
    cut = dataclasses.replace(streamed, response=stream.split("\n\n")[0] + "\n\n")
    traj = _load(fx, [streamed, cut])
    first, second = (s.view for s in traj.steps)
    assert first.kind is StepKind.MODEL_CALL
    assert first.response_text == "issue_refund(order_id = A-1) (streamed)"
    assert first.status is StepStatus.OK
    assert traj.tokens() == 120
    assert second.response_text == " (streamed)"


def test_tokens_fall_back_to_the_outcome_when_no_usage(fx) -> None:
    result = fx.outcome(prompt_tokens=7, completion_tokens=3)
    traj = trajectory(read_cassette(fx.write([fx.model("a", content="x", usage=None)], result=result)))
    assert traj.tokens() == 10


def test_notification_and_other_frames(fx) -> None:
    note = fx.Step(
        Channel.TOOL,
        '{"jsonrpc":"2.0","method":"notifications/initialized"}',
        "notifications/initialized",
        None,
        kind=FrameKind.NOTIFICATION,
    )
    other = fx.Step(
        Channel.TOOL,
        '{"jsonrpc":"2.0","id":0,"method":"tools/list","params":{"_meta":{"x":1},"cursor":"c"}}',
        "tools/list",
        '{"jsonrpc":"2.0","id":0,"result":{"tools":[]}}',
    )
    unknown = fx.Step(
        Channel.TOOL,
        "garbage\nline",
        None,
        '{"jsonrpc":"2.0","id":0,"result":{"content":[{"type":"text","text":"hi"}]}}',
        key="",
    )
    traj = _load(fx, [note, other, unknown])
    views = [s.view for s in traj.steps]
    assert (views[0].kind, views[0].title, views[0].response_text) == (
        StepKind.NOTIFICATION,
        "notifications/initialized",
        "",
    )
    assert (views[1].kind, views[1].title, views[1].request_text) == (
        StepKind.OTHER,
        "tools/list",
        "cursor = c",
    )
    assert views[1].response_text == '{"tools":[]}'
    assert views[2].title == "unknown"
    assert views[2].request_text == "garbage\\nline"
    assert views[2].response_text == "hi"
    assert traj.steps[2].identity.startswith("tool:body:")


def test_trajectory_view_fields(fx) -> None:
    directory = fx.write(
        [fx.final("a")], subject="calendar", task="calendar-02", plan="mixed-30", seed=9, trial=3
    )
    view = trajectory(read_cassette(directory)).view("baseline")
    manifest = read_manifest(directory)
    assert (view.id, view.label, view.subject, view.task) == (
        manifest.trajectory_hash,
        "baseline",
        "calendar",
        "calendar-02",
    )
    assert (view.fault_plan, view.seed, view.trial, view.simulated, view.tokens) == (
        "mixed-30",
        9,
        3,
        True,
        15,
    )
    assert trajectory(read_cassette(directory)).view("candidate", tokens=0).tokens == 0


def test_blob_and_base64_bodies(fx) -> None:
    big = '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"compare","arguments":{"ids":[1]}}}'
    step = fx.Step(Channel.TOOL, big, "tools/call", None, blob=big.encode())
    traj = _load(fx, [step])
    assert traj.steps[0].view.title == "compare"
    assert body_text(Body(size=2, b64=base64.b64encode(b"\xffA").decode()), lambda _d: b"") == "�A"
    assert body_text(Body(size=0), lambda _d: b"") == ""


def test_missing_and_malformed_cassettes(tmp_path, fx) -> None:
    with pytest.raises(CassetteReadError, match="does not exist"):
        read_manifest(tmp_path)
    with pytest.raises(CassetteReadError, match="does not exist"):
        read_steps(tmp_path)
    (tmp_path / "manifest.json").write_text("{}")
    with pytest.raises(CassetteReadError):
        read_manifest(tmp_path)
    (tmp_path / "frames.jsonl").write_text("\n{bad}\n")
    with pytest.raises(CassetteReadError, match=":2:"):
        read_steps(tmp_path)
    directory = fx.write([fx.Step(Channel.TOOL, "x", None, None, blob=b"x")])
    blobs = directory.parents[3] / "blobs"
    for blob in blobs.iterdir():
        blob.unlink()
    with pytest.raises(CassetteReadError, match="blob"):
        trajectory(read_cassette(directory))


def test_text_is_escaped_and_shortened() -> None:
    assert escape("a\nb\tc\x1b[31m\u202e") == "a\\nb\\tc\\x1b[31m\\u202e"
    assert shorten("x" * 200) == "x" * 157 + "..."
    assert len(shorten("y" * 161)) == 160
    assert shorten("short") == "short"
