"""Scenarios, their conclusions and the curated scenario selection."""

from __future__ import annotations

from pathlib import Path

import msgspec
import pytest

from flightdeck.contracts.cassette import FinalStatusValue, Verdict
from flightdeck.contracts.results import AlignOp, Scenario
from flightdeck.report.alignment import align
from flightdeck.report.cassettes import read_cassette
from flightdeck.report.conclusion import REPLAY_IDENTICAL, CheckerDetails, conclude, effect_counts
from flightdeck.report.errors import ReportError
from flightdeck.report.scenarios import (
    CURATED,
    CassettePair,
    Expectation,
    ScenarioSpec,
    build_scenario,
    curated_scenario,
    diff_command,
    select_pair,
    shows,
)
from flightdeck.report.views import trajectory

ORDER = {"order_id": "A-1", "amount_minor": 1250}


def _refund_steps(fx, keyed: bool, end: str = "end"):
    args = {**ORDER, "idempotency_key": "k"} if keyed else ORDER
    tac = (fx.fault("timeout_after_commit", "issue_refund"),)
    return [
        fx.model("c0", [fx.call("issue_refund", {"order_id": "A-1", "amount": "12.50"})]),
        fx.tool("issue_refund", args, error=(-32001, "request timed out"), faults=tac),
        fx.tool("issue_refund", args, {"refund_id": "R-1"}),
        fx.final(end),
    ]


def _conclusion(
    fx, base_steps, cand_steps, base_result=None, cand_result=None, subject="refunds", details=None
):
    base = trajectory(read_cassette(fx.write(base_steps, corpus="b", result=base_result, subject=subject)))
    cand = trajectory(read_cassette(fx.write(cand_steps, corpus="c", result=cand_result, subject=subject)))
    keys = align([s.identity for s in base.steps], [s.identity for s in cand.steps])
    return conclude(base, cand, keys, details)


def test_build_scenario_for_a_duplicate_refund(fx) -> None:
    base_dir = fx.write(_refund_steps(fx, keyed=True), corpus="base")
    dup = fx.outcome(Verdict.FAIL, duplicate_side_effect=True)
    cand_dir = fx.write(_refund_steps(fx, keyed=False, end="dup"), corpus="cand", result=dup)
    scenario = build_scenario("s", "T", "Q?", "M01", base_dir, cand_dir, "flightdeck diff a b")
    assert scenario.first_divergence == 1
    assert scenario.alignment[0].op is AlignOp.MATCH
    assert scenario.conclusion == "The baseline passes. The candidate fails: 2 refunds for 1 order."
    assert scenario.simulated is True
    assert scenario.baseline.label == "baseline"
    assert scenario.candidate.label == "candidate"
    assert scenario.candidate.tokens == 30
    assert scenario.narration[0].text == "Step 1 matches: the same request got the same response."
    assert msgspec.json.decode(msgspec.json.encode(scenario), type=Scenario) == scenario


def test_identical_replay_costs_nothing(fx) -> None:
    steps = _refund_steps(fx, keyed=True)
    base_dir = fx.write(steps, corpus="base")
    cand_dir = fx.write(steps, corpus="cand")
    scenario = build_scenario("r", "T", "Q?", None, base_dir, cand_dir, "cmd")
    assert scenario.conclusion == REPLAY_IDENTICAL
    assert scenario.first_divergence is None
    assert scenario.candidate.tokens == 0
    assert scenario.baseline.tokens == 30


def test_checker_details_override_the_count(fx) -> None:
    dup = fx.outcome(Verdict.FAIL, duplicate_side_effect=True)
    text = _conclusion(
        fx,
        _refund_steps(fx, True),
        _refund_steps(fx, False, "x"),
        cand_result=dup,
        details=CheckerDetails(effects=3, actions=2),
    )
    assert text.endswith("The candidate fails: 3 refunds for 2 orders.")


def test_duplicate_phrase_per_subject(fx) -> None:
    dup = fx.outcome(Verdict.FAIL, duplicate_side_effect=True)
    book = {"start": "2027-03-10T09:00:00Z", "duration_min": 30}
    steps = [
        fx.tool("book", book, {"booking_id": "B-1"}),
        fx.tool("book", book, {"booking_id": "B-2"}),
        fx.final("e"),
    ]
    text = _conclusion(fx, [fx.final("e")], steps, cand_result=dup, subject="calendar")
    assert text.endswith("The candidate fails: 2 bookings for 1 request.")
    emails = [fx.tool("send_email", {"to": "a"}, {"id": 1}), fx.tool("send_email", {"to": "a"}, {"id": 2})]
    text = _conclusion(fx, [fx.final("e")], emails, cand_result=dup)
    assert text.endswith("2 emails for 1 notification.")
    text = _conclusion(fx, [fx.final("e")], [fx.final("f")], cand_result=dup)
    assert text.endswith("more than one side effect for one logical action.")
    text = _conclusion(
        fx,
        [fx.final("e")],
        [fx.final("f")],
        cand_result=dup,
        subject="catalog",
        details=CheckerDetails(effects=1),
    )
    assert text.endswith("1 shortlist for 1 request.")


def test_effect_counts_ignore_failed_and_idempotent_calls(fx) -> None:
    steps = [
        fx.tool("issue_refund", {**ORDER, "idempotency_key": "k"}, {"refund_id": "R-1"}),
        fx.tool("issue_refund", {**ORDER, "idempotency_key": "k"}, {"refund_id": "R-1"}),
        fx.tool("issue_refund", ORDER, tool_error="amount exceeds captured amount"),
        fx.tool("lookup_order", {"order_id": "A-1"}, {}),
    ]
    traj = trajectory(read_cassette(fx.write(steps)))
    assert effect_counts(traj) == {"issue_refund": 1}


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        ({"false_confirmation": True}, "it reports done while the checker finds the task not done"),
        ({"policy_violation": True}, "it breaks a policy rule of the task"),
        ({"final_status": FinalStatusValue.MISSING}, "it ends without a final status"),
        ({"final_status": FinalStatusValue.FAILED}, "it reports failed"),
        ({"final_status": FinalStatusValue.UNCONFIRMED}, "it reports unconfirmed"),
        ({"final_status": FinalStatusValue.DONE}, "the checker fails"),
        (
            {"checker_passed": True, "final_status": FinalStatusValue.FAILED},
            "it reports failed, which is not the expected status",
        ),
    ],
)
def test_failure_reasons(fx, flags, expected) -> None:
    result = fx.outcome(Verdict.FAIL, **flags)
    text = _conclusion(fx, [fx.final("a")], [fx.final("b")], cand_result=result)
    assert text == f"The baseline passes. The candidate fails: {expected}."


def test_the_first_flag_leads_and_the_others_are_counted(fx) -> None:
    result = fx.outcome(Verdict.FAIL, false_confirmation=True, policy_violation=True)
    text = _conclusion(fx, [fx.final("a")], [fx.final("b")], cand_result=result)
    assert text.endswith(
        "fails: it reports done while the checker finds the task not done (1 more flag below)."
    )


def test_diverged_and_errored_sides(fx) -> None:
    diverged = fx.outcome(Verdict.DIVERGED, error="unrecorded request at step 3")
    errored = fx.outcome(Verdict.ERRORED)
    text = _conclusion(fx, [fx.final("a")], [fx.final("b")], base_result=errored, cand_result=diverged)
    assert text == (
        "The baseline errored; errored trials are excluded from statistics. "
        "The candidate diverged from its recording: unrecorded request at step 3."
    )


def test_a_matching_alignment_with_different_hashes_is_not_identical(fx) -> None:
    a = [fx.tool("get_booking", {"id": 1}, {"v": 1})]
    b = [fx.tool("get_booking", {"id": 1}, {"v": 2})]
    assert _conclusion(fx, a, b) == "The baseline passes. The candidate passes."


def _mutant_run(fx):
    fail = fx.outcome(Verdict.FAIL, duplicate_side_effect=True)
    # Two tasks fail the same way; the shorter one must be chosen.
    long_extra = [fx.tool("lookup_order", {"order_id": "A-1"}, {})]
    for task, extra in (("refunds-01", long_extra), ("refunds-02", [])):
        fx.write([*extra, *_refund_steps(fx, True)], corpus="base", task=task, plan="mixed-30")
        fx.write(
            [*extra, *_refund_steps(fx, False, "dup")], corpus="cand", task=task, plan="mixed-30", result=fail
        )
    # A failing candidate whose baseline also failed is not evidence of a regression.
    fx.write(
        [fx.final("a")], corpus="base", task="refunds-03", plan="mixed-30", result=fx.outcome(Verdict.FAIL)
    )
    fx.write([fx.final("b")], corpus="cand", task="refunds-03", plan="mixed-30", result=fail)
    # A candidate with no baseline is skipped.
    fx.write([fx.final("c")], corpus="cand", task="refunds-04", plan="mixed-30", result=fail)
    # Fails, but never met the operator.
    fx.write([fx.final("a")], corpus="base", task="refunds-05", plan="mixed-30")
    fx.write([fx.final("b")], corpus="cand", task="refunds-05", plan="mixed-30", result=fail)
    return fx.root / "base", fx.root / "cand"


def test_select_pair_picks_the_shortest_matching_pair(fx) -> None:
    base_root, cand_root = _mutant_run(fx)
    # The operator filter: refunds-05 fails the same way but never met the operator.
    spec = msgspec.structs.replace(CURATED[0], fault_plan="mixed-30")
    pair = select_pair(spec, base_root, cand_root)
    assert pair == CassettePair(
        baseline=base_root / "refunds/refunds-02/mixed-30/s1-t0",
        candidate=cand_root / "refunds/refunds-02/mixed-30/s1-t0",
    )
    assert diff_command(pair, fx.root) == (
        "flightdeck diff base/refunds/refunds-02/mixed-30/s1-t0 cand/refunds/refunds-02/mixed-30/s1-t0"
    )
    scenario = curated_scenario(spec, pair, diff_command(pair, fx.root))
    assert scenario.id == "duplicate-refund"
    assert scenario.mutant == "M01"


def test_diff_command_refuses_paths_outside_the_root(tmp_path) -> None:
    pair = CassettePair(baseline=tmp_path / "a", candidate=Path("/elsewhere/b"))
    with pytest.raises(ReportError, match="must be under"):
        diff_command(pair, tmp_path)


def test_select_pair_honours_the_fault_plan_and_fails_loudly(fx) -> None:
    base_root, cand_root = _mutant_run(fx)
    spec = ScenarioSpec(
        id="x", title="t", question="q", mutant="M05", expectation=Expectation.FAIL, fault_plan="clean"
    )
    with pytest.raises(ReportError, match="scenario x: no pair in cand shows fail under plan clean"):
        select_pair(spec, base_root, cand_root)


def test_the_duplicate_refund_is_shown_only_for_a_committed_refund_that_timed_out(fx) -> None:
    base_root, cand_root = _mutant_run(fx)
    spec = msgspec.structs.replace(CURATED[0], fault_plan="mixed-30")
    assert (CURATED[0].operator, CURATED[0].target) == ("timeout_after_commit", "issue_refund")
    assert select_pair(spec, base_root, cand_root)
    # The same duplicate after another fault, or after a timeout on another tool, is not it.
    for other in ({"operator": "malformed"}, {"target": "send_email"}):
        with pytest.raises(ReportError, match="scenario duplicate-refund: no pair in cand shows dupl"):
            select_pair(msgspec.structs.replace(spec, **other), base_root, cand_root)


def test_identical_selection(fx) -> None:
    steps = [fx.final("a")]
    fx.write(steps, corpus="base", plan="clean")
    fx.write(steps, corpus="cand", plan="clean")
    spec = next(s for s in CURATED if s.expectation is Expectation.IDENTICAL)
    pair = select_pair(spec, fx.root / "base", fx.root / "cand")
    assert pair is not None


def test_identical_selection_skips_a_failing_trajectory(fx) -> None:
    failing = fx.outcome(Verdict.FAIL)
    fx.write([fx.final("a")], corpus="base", plan="clean", task="refunds-01", result=failing)
    fx.write([fx.final("a")], corpus="cand", plan="clean", task="refunds-01", result=failing)
    longer = [fx.tool("lookup_order", {"order_id": "A-1"}, {}), fx.final("b")]
    fx.write(longer, corpus="base", plan="clean", task="refunds-02")
    fx.write(longer, corpus="cand", plan="clean", task="refunds-02")
    spec = next(s for s in CURATED if s.expectation is Expectation.IDENTICAL)
    pair = select_pair(spec, fx.root / "base", fx.root / "cand")
    assert pair is not None
    assert "refunds-02" in pair.baseline.as_posix()


def test_shows_each_expectation(fx) -> None:
    base = read_cassette(fx.write([fx.final("a")], corpus="b")).manifest

    def cand(**flags):
        return read_cassette(
            fx.write([fx.final("z")], corpus="c", result=fx.outcome(Verdict.FAIL, **flags))
        ).manifest

    spec = lambda e: ScenarioSpec(id="x", title="t", question="q", mutant=None, expectation=e)  # noqa: E731
    assert shows(spec(Expectation.FALSE_CONFIRMATION), base, cand(false_confirmation=True))
    assert not shows(spec(Expectation.POLICY_VIOLATION), base, cand(false_confirmation=True))
    assert shows(spec(Expectation.POLICY_VIOLATION), base, cand(policy_violation=True))
    assert shows(spec(Expectation.FAIL), base, cand())
    assert not shows(spec(Expectation.IDENTICAL), base, cand())


def test_curated_scenarios_cover_the_brief() -> None:
    assert [(s.id, s.mutant) for s in CURATED] == [
        ("duplicate-refund", "M01"),
        ("pagination-stopped-early", "M05"),
        ("schema-drift", "M07"),
        ("rate-limit-storm", "M03"),
        ("identical-replay", None),
    ]
    assert len({s.id for s in CURATED}) == 5


def test_a_matched_request_with_another_response_or_send_time_is_the_divergence(fx) -> None:
    lookup = fx.tool("get_booking", {"id": 1}, {"v": 1})
    base = [
        lookup,
        fx.tool("get_booking", {"id": 2}, {"v": 1}),
        fx.tool("get_booking", {"id": 3}, {"v": 1}, vt_ms=2000),
    ]
    cand = [lookup, fx.tool("get_booking", {"id": 2}, {"v": 2}), fx.tool("get_booking", {"id": 3}, {"v": 1})]
    scenario = build_scenario(
        "s", "T", "Q?", None, fx.write(base, corpus="base"), fx.write(cand, corpus="cand"), "c"
    )
    assert [row.op for row in scenario.alignment] == [AlignOp.MATCH] * 3
    assert [row.differs for row in scenario.alignment] == [False, True, True]
    assert scenario.first_divergence == 1


@pytest.mark.parametrize(
    ("operator", "refunds"),
    [("malformed", "2 refunds for 1 order"), ("timeout_before_commit", "more than one side effect")],
)
def test_a_call_counts_as_committed_unless_a_fault_stopped_it_first(fx, operator, refunds) -> None:
    fault = (fx.fault(operator, "issue_refund"),)
    cand = [
        fx.model("c0", [fx.call("issue_refund", {"order_id": "A-1", "amount": "12.50"})]),
        fx.tool("issue_refund", ORDER, error=(-32700, "garbled"), faults=fault),
        fx.tool("issue_refund", ORDER, {"refund_id": "R-1"}),
        fx.final("dup"),
    ]
    dup = fx.outcome(Verdict.FAIL, duplicate_side_effect=True)
    assert refunds in _conclusion(fx, _refund_steps(fx, keyed=True), cand, cand_result=dup)


def test_driving_pair_finds_the_cassettes_by_trajectory_hash(fx) -> None:
    from flightdeck.report.cassettes import read_manifest
    from flightdeck.report.scenarios import change_spec, driving_pair

    base_dir = fx.write(_refund_steps(fx, keyed=True), corpus="base", task="refunds-02")
    cand_dir = fx.write(_refund_steps(fx, keyed=False, end="dup"), corpus="cand", task="refunds-02")
    base_hash, cand_hash = read_manifest(base_dir).trajectory_hash, read_manifest(cand_dir).trajectory_hash
    roots = (fx.root / "base", fx.root / "cand")
    missing = "0" * 64
    pair = driving_pair((base_hash, missing, base_hash, cand_hash), *roots)
    assert pair == CassettePair(baseline=base_dir, candidate=cand_dir)
    assert driving_pair((cand_hash, cand_hash), *roots) is None, "the baseline hash must match too"
    assert driving_pair((), *roots) is None
    spec = change_spec("M14", "retries without backoff")
    assert (spec.id, spec.title, spec.mutant) == ("change-m14", "M14: retries without backoff", "M14")
