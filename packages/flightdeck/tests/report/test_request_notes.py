"""Two steps whose excerpts read the same are told apart by what differs in the record."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from flightdeck.report.alignment import align
from flightdeck.report.cassettes import read_cassette
from flightdeck.report.differences import focused
from flightdeck.report.narration import narrate
from flightdeck.report.request_notes import answer_note, request_note
from flightdeck.report.views import trajectory
from flightdeck_core.types import Channel


def _function(name: str, description: str = "d") -> dict[str, object]:
    return {"type": "function", "function": {"name": name, "description": description}}


def _asked(fx, content: str = "hi", **request: object):
    """A model step whose request has the given fields; the last message is always the same."""
    step = fx.model("go", content=content)
    return replace(step, request=json.dumps({**json.loads(step.request), **request}))


def _conversation(middle: dict[str, object]) -> list[dict[str, object]]:
    return [{"role": "system", "content": "s"}, middle, {"role": "user", "content": "go"}]


def _sides(fx, base_steps, cand_steps):
    base, cand = (trajectory(read_cassette(fx.corpus.write(steps))) for steps in (base_steps, cand_steps))
    return base, cand, align([s.identity for s in base.steps], [s.identity for s in cand.steps])


def _cards(fx, base_steps, cand_steps, name: str = "request") -> list[str]:
    return [
        getattr(side.steps[-1].view, f"{name}_text") for side in focused(*_sides(fx, base_steps, cand_steps))
    ]


def _story(fx, base_steps, cand_steps) -> list[str]:
    return [step.text for step in narrate(*_sides(fx, base_steps, cand_steps))]


def test_a_tool_only_one_model_is_offered(fx) -> None:
    base = [_asked(fx, tools=[_function("refund"), _function("status")])]
    cand = [_asked(fx, tools=[_function("refund")])]
    assert _cards(fx, base, cand) == [
        "2 tools offered, with status; 2 messages; last user: go",
        "1 tool offered, without status; 2 messages; last user: go",
    ]
    assert _story(fx, base, cand) == [
        "Step 1: the model requests differ (only the baseline's model is offered status), "
        "and both models answer hi."
    ]


def test_a_tool_replaced_by_another(fx) -> None:
    base, cand, _ = _sides(fx, [_asked(fx, tools=[_function("a")])], [_asked(fx, tools=[_function("b")])])
    note = request_note(base.steps[0], cand.steps[0])
    assert note is not None
    assert note.clause == "only the baseline's model is offered a and only the candidate's model is offered b"
    assert note.cand == "1 tool offered, with b and without a"


def test_a_difference_carried_from_an_earlier_step(fx) -> None:
    def asked(refund: str):
        content = json.dumps({"ok": True, "result": {"refund_id": refund}})
        return [_asked(fx, messages=_conversation({"role": "tool", "content": content}))]

    base, cand = asked("R-3"), asked("R-4")
    where = "message 2, an earlier tool result, differs: result.refund_id is"
    assert _cards(fx, base, cand) == [f"{where} {r}; 3 messages; last user: go" for r in ("R-3", "R-4")]
    assert f"({where} R-3 in the baseline and R-4 in the candidate)" in _story(fx, base, cand)[0]


@pytest.mark.parametrize(
    ("one", "two", "clause"),
    [
        (
            {"temperature": 0},
            {"temperature": 1},
            "the request differs: temperature is 0 in the baseline and 1 in the candidate",
        ),
        (
            {"messages": _conversation({"role": "system", "content": "be brief"})},
            {"messages": _conversation({"role": "system", "content": "be kind"})},
            "message 2, the system message, differs: "
            "content is be brief in the baseline and be kind in the candidate",
        ),
        (
            {"tools": [_function("a", "old")]},
            {"tools": [_function("a", "new")]},
            "the definition of a: description is old in the baseline and new in the candidate",
        ),
    ],
)
def test_other_parts_of_a_model_request(fx, one, two, clause) -> None:
    base, cand, _ = _sides(fx, [_asked(fx, **one)], [_asked(fx, **two)])
    note = request_note(base.steps[0], cand.steps[0])
    assert note is not None
    assert note.clause == clause


def test_no_note_when_the_texts_show_the_difference_or_nothing_differs(fx) -> None:
    base, cand, _ = _sides(fx, [fx.model("a"), fx.model("c")], [fx.model("b"), fx.model("c")])
    assert request_note(base.steps[0], cand.steps[0]) is None
    assert request_note(base.steps[1], cand.steps[1]) is None
    assert answer_note(base.steps[1], cand.steps[1]) is None


def test_only_the_message_id_differs(fx) -> None:
    step = fx.tool("search", {"q": "x"}, {"n": 1})
    renumbered = {**json.loads(step.response), "id": 7}
    base, cand = [step], [replace(step, response=json.dumps(renumbered))]
    assert _cards(fx, base, cand, "response") == ['message id 1; {"n":1}', 'message id 7; {"n":1}']
    assert _story(fx, base, cand) == [
        "Step 1: both send the same request to search and get the same answer; "
        "only the message id differs, 1 in the baseline and 7 in the candidate."
    ]


def _limited_then(fx, vt_ms: int, *later):
    limit = (fx.fault("rate_limit", "sim", Channel.MODEL, retry_after_s=2),)
    return [
        fx.model("a", status=429, faults=limit),
        replace(fx.model("a", content="ok"), vt_ms=vt_ms),
        *later,
    ]


def test_a_wait_only_one_side_made_is_told_first_and_once(fx) -> None:
    base = _limited_then(fx, 2000, replace(fx.model("b", content="end"), vt_ms=2000))
    cand = _limited_then(fx, 0, fx.model("b", content="end"))
    texts = _story(fx, base, cand)
    assert texts[1] == (
        "Step 2: the baseline sends this at 2000 ms virtual time after waiting 2 s, "
        "the candidate at 0 ms virtual time without waiting the 2 s it was told to."
    )
    assert sum("virtual time" in text for text in texts) == 1
