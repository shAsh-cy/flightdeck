"""LCS alignment over request identities."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from flightdeck.contracts.results import AlignedRow, AlignOp
from flightdeck.report.alignment import align

keys = st.lists(st.sampled_from("abcde"), max_size=14)


def _lcs_length(a: list[str], b: list[str]) -> int:
    previous = [0] * (len(b) + 1)
    for x in a:
        current = [0]
        for j, y in enumerate(b):
            current.append(previous[j] + 1 if x == y else max(previous[j + 1], current[j]))
        previous = current
    return previous[-1]


@given(keys, keys)
def test_every_step_appears_exactly_once_and_in_order(base: list[str], cand: list[str]) -> None:
    rows = align(base, cand).rows
    assert [row.base for row in rows if row.base is not None] == list(range(len(base)))
    assert [row.cand for row in rows if row.cand is not None] == list(range(len(cand)))


@given(keys, keys)
def test_matches_pair_equal_keys_and_are_a_longest_common_subsequence(
    base: list[str], cand: list[str]
) -> None:
    rows = align(base, cand).rows
    matches = [row for row in rows if row.op is AlignOp.MATCH]
    for row in matches:
        assert row.base is not None
        assert row.cand is not None
        assert base[row.base] == cand[row.cand]
    assert len(matches) == _lcs_length(base, cand)
    for row in rows:
        assert (row.op is AlignOp.BASE_ONLY) == (row.cand is None)
        assert (row.op is AlignOp.CAND_ONLY) == (row.base is None)


@given(keys)
def test_identical_inputs_give_only_matches(steps: list[str]) -> None:
    result = align(steps, list(steps))
    assert all(row.op is AlignOp.MATCH for row in result.rows)
    assert result.first_divergence is None


@given(keys, keys)
def test_result_is_deterministic(base: list[str], cand: list[str]) -> None:
    assert align(base, cand) == align(list(base), list(cand))


@given(keys, keys)
def test_first_divergence_is_the_first_non_match(base: list[str], cand: list[str]) -> None:
    result = align(base, cand)
    ops = [row.op for row in result.rows]
    if all(op is AlignOp.MATCH for op in ops):
        assert result.first_divergence is None
    else:
        assert result.first_divergence is not None
        assert ops[result.first_divergence] is not AlignOp.MATCH
        assert all(op is AlignOp.MATCH for op in ops[: result.first_divergence])


def test_tie_rule_lists_baseline_steps_before_candidate_steps() -> None:
    rows = align(["a", "x", "c"], ["a", "y", "c"]).rows
    assert rows == (
        AlignedRow(op=AlignOp.MATCH, base=0, cand=0),
        AlignedRow(op=AlignOp.BASE_ONLY, base=1, cand=None),
        AlignedRow(op=AlignOp.CAND_ONLY, base=None, cand=1),
        AlignedRow(op=AlignOp.MATCH, base=2, cand=2),
    )


def test_tie_rule_takes_the_earliest_match() -> None:
    # "a" could match either candidate "a"; the walk matches the first one.
    rows = align(["a"], ["a", "a"]).rows
    assert rows[0] == AlignedRow(op=AlignOp.MATCH, base=0, cand=0)
    assert rows[1] == AlignedRow(op=AlignOp.CAND_ONLY, base=None, cand=1)


def test_inserted_retries_leave_the_rest_matched() -> None:
    result = align(["m", "t", "m2"], ["m", "t", "t", "t", "m2"])
    assert [row.op for row in result.rows] == [
        AlignOp.MATCH,
        AlignOp.MATCH,
        AlignOp.CAND_ONLY,
        AlignOp.CAND_ONLY,
        AlignOp.MATCH,
    ]
    assert result.first_divergence == 2


def test_empty_sides() -> None:
    assert align([], []).rows == ()
    assert align([], ["a"]).rows == (AlignedRow(op=AlignOp.CAND_ONLY, base=None, cand=0),)
    assert align(["a"], []).first_divergence == 0
