"""The simulated model's parts: conversation parsing, references, selection, perturbation."""

from __future__ import annotations

import json

import pytest

from flightdeck_subjects.contracts import ScriptStep, ToolEnvelope
from flightdeck_subjects.simulated.conversation import Envelope, parse_conversation, parse_envelope
from flightdeck_subjects.simulated.decide import CallStep, Finish
from flightdeck_subjects.simulated.ledger import Ledger, Script, build_ledger
from flightdeck_subjects.simulated.mistakes import make_mistake, perturb_arguments, perturb_value
from flightdeck_subjects.simulated.resolve import Resolver, select

# ---------------------------------------------------------------- conversation


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (ToolEnvelope(ok=True, result={"a": 1}).to_json(), Envelope(ok=True, result={"a": 1})),
        (
            ToolEnvelope(ok=True, result=[], complete=False).to_json(),
            Envelope(ok=True, result=[], complete=False),
        ),
        (
            [
                {"type": "text", "text": '{"ok": false, '},
                {"type": "text", "text": '"error": {"kind": "tool"}}'},
            ],
            Envelope(ok=False, kind="tool"),
        ),
        ('{"ok": false}', Envelope(ok=False, kind="malformed")),
        ("not json", Envelope(ok=False, kind="malformed")),
        ('{"ok": "yes"}', Envelope(ok=False, kind="malformed")),
        ("[1]", Envelope(ok=False, kind="malformed")),
        (None, Envelope(ok=False, kind="malformed")),
    ],
)
def test_parse_envelope(content: object, expected: Envelope) -> None:
    assert parse_envelope(content) == expected


def test_parse_conversation_pairs_calls_with_replies() -> None:
    request = {
        "tools": [{"type": "function", "function": {"name": "a"}}, {"type": "function"}, "junk"],
        "messages": [
            "junk",
            {"role": "system", "content": "s"},
            {
                "role": "assistant",
                "tool_calls": [
                    {"id": "c1", "function": {"name": "a", "arguments": {"x": 1}}},
                    {"id": "c2", "function": {"name": "a", "arguments": "[1]"}},
                    {"id": "c3", "function": {"name": "final_status", "arguments": "{}"}},
                    {"id": "c4", "function": {"name": "a", "arguments": "{}"}},
                    {"id": "c5"},
                    "junk",
                ],
            },
            {"role": "tool", "tool_call_id": "c1", "content": ToolEnvelope(ok=True).to_json()},
            {"role": "tool", "tool_call_id": "c2", "content": ToolEnvelope(ok=True).to_json()},
            {"role": "tool", "tool_call_id": "c3", "content": ToolEnvelope(ok=True).to_json()},
            {"role": "assistant", "content": "thinking"},
        ],
    }
    conversation = parse_conversation(request)
    assert conversation.turn == 2
    assert conversation.tools == frozenset({"a"})
    assert conversation.offers("a")
    assert not conversation.offers("b")
    first, second = conversation.turns
    assert [(e.call.id, e.call.arguments) for e in first.exchanges] == [("c1", {"x": 1}), ("c2", None)]
    assert second.exchanges == ()


def test_conversation_without_tools_offers_everything() -> None:
    conversation = parse_conversation({"messages": "bad"})
    assert (conversation.turn, conversation.turns, conversation.tools) == (0, (), None)
    assert conversation.offers("anything")


# ---------------------------------------------------------------- references and selection


def resolver(
    results: dict[int, object] | None = None, seen: dict[str, list[dict[str, object]]] | None = None
) -> Resolver:
    return Resolver(result_of=(results or {}).get, seen=seen or {})


def test_references_walk_dicts_and_lists() -> None:
    r = resolver({0: {"items": [{"id": "a"}, {"id": "b"}], "n": 3}, 2: "whole"})
    assert r.resolve("$0.items.1.id") == "b"
    assert r.resolve("$0.n") == 3
    assert r.resolve("$2") == "whole"
    assert r.resolve("$0.items.9.id") is None
    assert r.resolve("$0.n.deeper") is None
    assert r.resolve("$1.anything") is None
    assert r.resolve("$not a reference") == "$not a reference"
    assert r.resolve(["$0.n", {"k": "$0.n"}, 5]) == [3, {"k": 3}, 5]
    assert r.arguments({"a": "$0.n", "b": None}) == {"a": 3, "b": None}


ITEMS = [
    {"id": "a", "price": "9.99", "kind": "x"},
    {"id": "b", "price": "12.50", "kind": "x"},
    {"id": "c", "price": "1.00", "kind": "y"},
    {"id": "d", "kind": "x"},
    {"id": "a", "price": "9.99", "kind": "x"},
]


def test_select_filters_orders_numerically_and_limits() -> None:
    seen = {"search": ITEMS}
    best = {"from": "search", "where": {"kind": "x"}, "order_by": "price", "desc": True, "field": "id"}
    assert select(best, seen) == "b"
    assert select({**best, "desc": False}, seen) == "a"
    assert select({**best, "limit": 3}, seen) == ["b", "a"]
    assert select({"from": "search", "limit": 2}, seen) == [ITEMS[0], ITEMS[1]]
    assert select({"from": "search", "where": {"kind": "z"}, "field": "id"}, seen) is None
    assert select({"from": "other", "limit": 0}, seen) is None
    assert resolver(seen=seen).resolve({"$select": {"from": "search", "field": "id"}}) == "a"


def test_select_orders_mixed_values_after_numbers() -> None:
    seen = {"s": [{"v": "high", "id": 1}, {"v": True, "id": 2}, {"v": 3, "id": 3}, {"v": "nan", "id": 4}]}
    assert select({"from": "s", "order_by": "v", "limit": 4, "field": "id"}, seen) == [3, 1, 4, 2]


# ---------------------------------------------------------------- mistakes


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (True, False),
        (4, 5),
        (1.5, 2.5),
        ("12.50", "12.51"),
        ("12.99", "13.00"),
        ("R-0099", "R-0100"),
        ("2027-03-10T09:00", "2027-03-10T09:01"),
        ("lamp", "lampx"),
        (["a", "b"], ["b", "a"]),
        (["a"], ["ax"]),
        (["a", "a"], None),
        ([{}], None),
        ([], None),
        ({"k": 1}, None),
        (None, None),
    ],
)
def test_perturb_value(value: object, expected: object) -> None:
    assert perturb_value(value) == expected


def test_perturb_arguments_picks_one_changeable_argument() -> None:
    arguments = {"a": None, "b": "O-1", "c": 7}
    assert perturb_arguments(arguments, 0.0) == {"a": None, "b": "O-2", "c": 7}
    assert perturb_arguments(arguments, 0.99) == {"a": None, "b": "O-1", "c": 8}
    assert perturb_arguments({"a": None}, 0.5) is None


def ledger_for(*purposes: str) -> Ledger:
    steps = tuple(ScriptStep(tool=f"t{i}", arguments={}, purpose=p) for i, p in enumerate(purposes))  # type: ignore[arg-type]
    return Ledger(Script(steps, lambda _: True))


def test_mistakes_that_do_not_fit_leave_the_correct_action() -> None:
    ledger = ledger_for("read", "verify")
    finish = Finish("failed", "x")
    assert make_mistake("wrong_argument", finish, ledger, 0.0) is finish
    no_arguments = CallStep(0, {})
    assert make_mistake("wrong_argument", no_arguments, ledger, 0.0) is no_arguments
    assert make_mistake("skip_verification", no_arguments, ledger, 0.0) is no_arguments
    assert make_mistake("skip_verification", CallStep(1, {}), ledger, 0.0) == Finish(
        "done", "all steps completed"
    )
    assert make_mistake("end_early", no_arguments, ledger, 0.0).status == "done"  # type: ignore[union-attr]


def test_script_relations() -> None:
    script = ledger_for("read", "write", "read", "verify", "notify", "verify", "write").script
    assert script.write_for(3) == 1
    assert script.write_for(0) is None
    assert script.verify_for(1) == 3
    assert script.verify_for(4) is None
    assert script.verify_for(6) is None
    blocked = Script(script.steps, lambda tool: tool != "t3")
    assert blocked.verify_for(1) is None


def test_ledger_ignores_calls_to_tools_outside_the_script() -> None:
    steps = (ScriptStep(tool="a", arguments={}, purpose="read"),)
    request = {
        "messages": [
            {"role": "assistant", "tool_calls": [{"id": "c", "function": {"name": "z", "arguments": "{}"}}]},
            {
                "role": "tool",
                "tool_call_id": "c",
                "content": json.dumps({"ok": True, "result": {"items": [1, {"k": 1}]}}),
            },
        ]
    }
    ledger = build_ledger(steps, parse_conversation(request))
    assert ledger.pointer() == 0
    assert ledger.attempts(0) == []
    assert ledger.resolver().seen == {"z": ({"k": 1},)}
    assert ledger.result_of(5) is None
