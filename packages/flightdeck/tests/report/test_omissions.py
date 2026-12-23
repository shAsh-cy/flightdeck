"""What a side leaves out has no step of its own, so the narration has to say it."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from flightdeck.contracts.cassette import Verdict
from flightdeck.report.alignment import align
from flightdeck.report.cassettes import read_cassette
from flightdeck.report.fault_text import fault_action
from flightdeck.report.narration import narrate
from flightdeck.report.views import fault_mark, trajectory
from flightdeck_core.types import Channel

QUERY = {"query": "lamp"}


def _story(fx, base_steps, cand_steps, **kwargs):
    base = trajectory(read_cassette(fx.write(base_steps, corpus="base")))
    cand = trajectory(read_cassette(fx.write(cand_steps, corpus="cand", **kwargs)))
    return narrate(base, cand, align([s.identity for s in base.steps], [s.identity for s in cand.steps]))


def _texts(fx, base_steps, cand_steps, **kwargs) -> list[str]:
    return [step.text for step in _story(fx, base_steps, cand_steps, **kwargs)]


def _failed_search(fx, operator: str = "timeout_before_commit"):
    return fx.tool(
        "search", QUERY, error=(-32001, "request timed out"), faults=(fx.fault(operator, "search"),)
    )


@pytest.mark.parametrize(
    ("operator", "how"),
    [
        ("timeout_before_commit", "timed out"),
        ("rate_limit", "was rate-limited"),
        ("server_error", "met a server error"),
        ("malformed", "came back malformed"),
        ("stale_read", "failed"),
    ],
)
def test_a_retry_that_is_not_made(fx, operator: str, how: str) -> None:
    failed = _failed_search(fx, operator)
    story = _story(
        fx,
        [failed, fx.tool("search", QUERY, {"n": 1}), fx.final("b")],
        [failed, fx.final("c", "failed", "gave up")],
    )
    assert story[1].text == f"The candidate does not retry the call to search that {how}."
    assert story[1].row == 1, "it opens the walkthrough at the first divergence"
    assert story[2].text.startswith("Baseline step 2: retries search")


def test_a_model_call_that_is_not_retried(fx) -> None:
    fault = (fx.fault("timeout", "sim", Channel.MODEL),)
    failed = fx.model("a", status=504, faults=fault)
    texts = _texts(fx, [failed, fx.model("a", content="hi")], [failed])
    assert "The candidate does not retry the model call that timed out." in texts


def test_the_baseline_can_be_the_side_that_does_not_retry(fx) -> None:
    failed = _failed_search(fx)
    texts = _texts(fx, [failed], [failed, fx.tool("search", QUERY, {"n": 1})])
    assert texts[1] == "The baseline does not retry the call to search that timed out."


def test_a_retry_made_by_both_is_no_omission(fx) -> None:
    failed, again = _failed_search(fx), fx.tool("search", QUERY, {"n": 1})
    texts = _texts(fx, [failed, again, fx.final("b")], [failed, again, fx.final("c")])
    assert not any("does not retry" in text for text in texts)


def test_a_run_that_ends_early(fx) -> None:
    shared = [fx.model("a", [fx.call("search", QUERY)]), fx.tool("search", QUERY, {"n": 1})]
    ended = fx.outcome(Verdict.FAIL, final_status="missing")
    story = _story(fx, [*shared, fx.final("b")], shared, result=ended)
    assert (story[1].row, story[1].text) == (
        2,
        "The candidate stops here after 1 model call, without a final status.",
    )
    assert story[2].text.startswith("Baseline step 3: asks the model")


def test_an_early_end_after_every_other_step_is_told_last(fx) -> None:
    limited = (fx.fault("rate_limit", "sim", Channel.MODEL, retry_after_s=2),)
    cand = [fx.model("a", status=429, faults=limited), fx.model("b", status=429, faults=limited)]
    ended = fx.outcome(Verdict.FAIL, final_status="missing")
    texts = _texts(fx, [fx.model("a", content="x"), fx.final("c")], cand, result=ended)
    assert texts[-1] == "The candidate stops here after 2 model calls, without a final status."


def _turns(fx, *results: tuple[str, dict[str, object]]):
    """Model steps of one conversation: each asks for a call, and the next carries its result."""
    messages: list[dict[str, object]] = [{"role": "user", "content": "go"}]
    steps = []
    for number in range(len(results) + 1):
        body = json.dumps({"model": "sim", "messages": messages})
        last = number == len(results)
        step = fx.final("x") if last else fx.model("x", [fx.call(results[number][0], {"amount": "65.50"})])
        steps.append(replace(step, request=body))
        if not last:
            name, result = results[number]
            call = {**fx.call(name, {}), "id": f"call_{number}"}
            answer = {"role": "tool", "tool_call_id": f"call_{number}", "content": json.dumps(result)}
            messages = [*messages, {"role": "assistant", "content": None, "tool_calls": [call]}, answer]
    return steps


REFUSED = {"ok": False, "error": {"kind": "malformed", "message": "amount must have at most 2 decimals"}}
ISSUED = {"ok": True, "error": None, "result": {}}


@pytest.mark.parametrize(("times", "often"), [(1, ""), (2, " twice"), (3, " 3 times")])
def test_a_call_the_harness_refuses(fx, times: int, often: str) -> None:
    asked, done = _turns(fx, ("refund", ISSUED))
    base = [asked, fx.tool("refund", {"amount_minor": 6550}, {"id": "R-1"}), done]
    story = _story(fx, base, _turns(fx, *[("refund", REFUSED)] * times))
    assert (story[1].row, story[1].text) == (
        1,
        f"The harness refuses the candidate's call to refund{often}, so it never reaches the server: "
        "amount must have at most 2 decimals.",
    )
    assert sum("harness" in step.text for step in story) == 1


def test_a_call_both_sides_had_refused_or_the_server_refused_is_not_told(fx) -> None:
    both = _turns(fx, ("refund", REFUSED))
    assert not any("harness" in text for text in _texts(fx, both, [*both, fx.model("extra", content="x")]))
    asked, done = _turns(fx, ("refund", REFUSED))
    by_server = [asked, fx.tool("refund", {"amount": 1}, tool_error="no"), done]
    assert not any("harness" in text for text in _texts(fx, [fx.final("b")], by_server))


def test_a_write_made_again_with_the_same_arguments(fx) -> None:
    mail = {"order_id": "A-1", "to": "a@example.com"}
    first, second = (fx.tool("send_email", mail, {"email_id": number}) for number in ("E-1", "E-2"))
    texts = _texts(fx, [first, fx.final("b")], [first, second, fx.final("c")])
    assert texts[1] == (
        "Candidate step 2: calls send_email again with the same arguments "
        "and the server records a second email."
    )


def test_an_explanation_is_told_once(fx) -> None:
    def offered(text: str, *names: str):
        step = fx.model(text, content="hi")
        tools = [{"type": "function", "function": {"name": name}} for name in names]
        return replace(step, request=json.dumps({**json.loads(step.request), "tools": tools}))

    base = [offered(text, "refund", "status") for text in ("a", "b")]
    texts = _texts(fx, base, [offered(text, "refund") for text in ("a", "b")])
    assert "(only the baseline's model is offered status)" in texts[0]
    assert texts[1] == "Step 2: the model requests differ, and both models answer hi."


def test_only_renames_that_occur_in_the_response_are_told(fx) -> None:
    renames = {"start": "start_time", "price_minor": "price"}
    mark = fault_mark(fx.fault("schema_drift", "find_slots", renames=renames))
    with_slots = {"result": {"structuredContent": {"items": [{"start_time": "09:00"}]}}}
    assert fault_action(mark, with_slots) == (
        "renames fields in the find_slots response (start to start_time) (schema_drift)"
    )
    assert fault_action(mark, {"result": {}}) == (
        "renames fields that the find_slots response does not have (schema_drift)"
    )
    assert "price_minor to price" in fault_action(mark)
