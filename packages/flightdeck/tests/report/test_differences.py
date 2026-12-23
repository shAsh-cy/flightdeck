"""Excerpts and field differences: the difference is found in the full text and always shown."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from flightdeck.report.alignment import align
from flightdeck.report.cassettes import read_cassette
from flightdeck.report.differences import focused
from flightdeck.report.fields import FieldDifference, field_differences, fields_clause
from flightdeck.report.text import windows
from flightdeck.report.views import trajectory

LIMIT = 40


def test_short_texts_are_whole() -> None:
    assert windows("booked", "cancelled", LIMIT) == ("booked", "cancelled")


def test_a_late_difference_moves_both_windows() -> None:
    shared = "a" * 100
    left, right = windows(f"{shared}LEFT{shared}", f"{shared}RIGHT{shared}", LIMIT)
    assert left.startswith("...aaa")
    assert left.endswith("aaa...")
    assert "LEFT" in left
    assert "RIGHT" in right


def test_an_early_difference_keeps_the_beginning() -> None:
    left, right = windows("left " + "a" * 100, "right " + "a" * 100, LIMIT)
    assert left.startswith("left aaa")
    assert right.startswith("right aaa")
    assert left.endswith("...")


def test_a_text_that_ends_where_the_other_goes_on() -> None:
    left, right = windows("a" * 100, "a" * 100 + "b", LIMIT)
    assert left != right
    assert right.endswith("ab")


@given(st.text("ab", max_size=200), st.text("ab", max_size=60), st.text("ab", max_size=60))
def test_different_texts_never_get_the_same_excerpt(shared: str, one: str, two: str) -> None:
    left, right = windows(shared + one, shared + two, LIMIT)
    assert (left == right) == (one == two)
    assert max(len(left), len(right)) <= LIMIT


def test_field_differences_name_nested_fields() -> None:
    base = {"items": [{"id": "P-1", "stock": 2}, {"id": "P-2"}], "ids": ["a"], "next": "5", "same": 1}
    cand = {"items": [{"id": "P-1", "stock": 3}], "ids": ["b"], "same": 1, "extra": None}
    assert field_differences(base, cand) == (
        FieldDifference("items[0].stock", "2", "3"),
        FieldDifference("items[1]", '{"id":"P-2"}', "absent"),
        FieldDifference("ids", '["a"]', '["b"]'),
        FieldDifference("next", "5", "absent"),
        FieldDifference("extra", "absent", "null"),
    )


def test_a_changed_type_is_a_difference() -> None:
    assert field_differences({"v": 1}, {"v": True}) == (FieldDifference("v", "1", "true"),)


def test_fields_clause_counts_the_rest() -> None:
    fields = [FieldDifference(name, "1", "2") for name in "abcd"]
    assert fields_clause(fields) == (
        "a is 1 in the baseline and 2 in the candidate; b is 1 in the baseline and 2 in the candidate; "
        "and 2 more"
    )


def test_cards_of_paired_steps_show_where_they_differ(fx) -> None:
    names = [f"Product number {n}" for n in range(20)]
    base = [
        fx.tool("search", {"q": "x"}, {"names": names, "version": 1}),
        fx.model("a", content="same"),
        fx.tool("compare", {"names": [*names, "left"]}, {"ok": True}),
    ]
    cand = [
        fx.tool("search", {"q": "x"}, {"names": names, "version": 2}),
        fx.tool("compare", {"names": [*names, "right"]}, {"ok": True}),
    ]
    b, c = (trajectory(read_cassette(fx.write(s, corpus=n))) for s, n in ((base, "base"), (cand, "cand")))
    keys = align([s.identity for s in b.steps], [s.identity for s in c.steps])
    left, right = focused(b, c, keys)
    assert '"version":1' in left.steps[0].view.response_text
    assert '"version":2' in right.steps[0].view.response_text
    assert "left" in left.steps[2].view.request_text
    assert "right" in right.steps[1].view.request_text
    # Unpaired and equal texts keep their excerpt from the start.
    assert left.steps[1] == b.steps[1]
    assert left.steps[2].view.response_text == b.steps[2].view.response_text
    assert b.steps[0].view.response_text == c.steps[0].view.response_text
