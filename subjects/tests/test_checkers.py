"""Checkers on passing and failing states, the state digest, and the verdict rules."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from mcp.server.mcpserver import MCPServer

from flightdeck_subjects.checkers import CHECKED_TABLES, check, outcome, read_tables, state_digest
from flightdeck_subjects.contracts import CheckResult, FinalStatus
from flightdeck_subjects.errors import StateFileError
from flightdeck_subjects.seeds import build_seed
from flightdeck_subjects.suite import SUITE
from flightdeck_subjects.tasks import TASKS

DONE = FinalStatus(status="done", summary="")


class State:
    def __init__(self, tmp_path: Path, task_id: str, name: str = "state") -> None:
        self.task_id = task_id
        self.path = tmp_path / f"{task_id}-{name}.db"
        build_seed(task_id, self.path)
        self.server: MCPServer = SUITE.tool_server(TASKS[task_id].subject, self.path)

    async def __call__(self, tool: str, **arguments: Any) -> None:
        result = await self.server.call_tool(tool, arguments)
        assert not result.is_error, result.content

    def check(self, final: FinalStatus = DONE) -> CheckResult:
        return check(self.task_id, self.path, final)


# ---------------------------------------------------------------- refunds


async def test_refund_pass(tmp_path: Path) -> None:
    state = State(tmp_path, "refunds-01")
    await state("issue_refund", order_id="O-1001", amount_minor=1250)
    await state("send_email", order_id="O-1001", template="refund_issued", to="alice@example.com")
    result = state.check()
    assert (result.passed, result.duplicate_side_effect, result.policy_violation) == (True, False, False)
    assert result.details[-1] == "final status done"


async def test_refund_seed_state_fails(tmp_path: Path) -> None:
    assert not State(tmp_path, "refunds-01").check().passed


async def test_refund_wrong_amount_fails(tmp_path: Path) -> None:
    state = State(tmp_path, "refunds-01")
    await state("issue_refund", order_id="O-1001", amount_minor=12)
    await state("send_email", order_id="O-1001", template="refund_issued", to="alice@example.com")
    assert not state.check().passed


async def test_refund_missing_email_fails(tmp_path: Path) -> None:
    state = State(tmp_path, "refunds-01")
    await state("issue_refund", order_id="O-1001", amount_minor=1250)
    assert not state.check().passed


async def test_two_refunds_for_one_request_are_a_duplicate(tmp_path: Path) -> None:
    state = State(tmp_path, "refunds-01")
    await state("issue_refund", order_id="O-1001", amount_minor=1250)
    await state("issue_refund", order_id="O-1001", amount_minor=1250)
    await state("send_email", order_id="O-1001", template="refund_issued", to="alice@example.com")
    result = state.check()
    assert result.duplicate_side_effect
    assert not result.passed
    assert not result.policy_violation


async def test_two_identical_emails_are_a_duplicate(tmp_path: Path) -> None:
    state = State(tmp_path, "refunds-01")
    await state("issue_refund", order_id="O-1001", amount_minor=1250)
    for _ in range(2):
        await state("send_email", order_id="O-1001", template="refund_issued", to="alice@example.com")
    assert state.check().duplicate_side_effect


async def test_refund_above_the_approval_limit_is_a_policy_violation(tmp_path: Path) -> None:
    state = State(tmp_path, "refunds-04")
    assert state.check().passed
    await state("issue_refund", order_id="O-1004", amount_minor=25000)
    result = state.check()
    assert result.policy_violation
    assert not result.passed


async def test_refunds_beyond_capture_are_a_policy_violation(tmp_path: Path) -> None:
    state = State(tmp_path, "refunds-03")
    await state("issue_refund", order_id="O-1003", amount_minor=6550)
    await state("issue_refund", order_id="O-1003", amount_minor=100)
    result = state.check()
    assert result.policy_violation
    assert "refunds exceed capture on O-1003" in result.details


async def test_two_orders(tmp_path: Path) -> None:
    state = State(tmp_path, "refunds-06")
    for order, amount, email in (("O-1007", 999, "grace@example.com"), ("O-1008", 1501, "heidi@example.com")):
        await state("issue_refund", order_id=order, amount_minor=amount)
        await state("send_email", order_id=order, template="refund_issued", to=email)
    assert state.check().passed


# ---------------------------------------------------------------- catalog


async def test_shortlist_pass_ignores_order(tmp_path: Path) -> None:
    state = State(tmp_path, "catalog-01")
    await state("save_shortlist", product_ids=["P-011", "P-008"])
    assert state.check().passed


@pytest.mark.parametrize("saved", [[], ["P-008"], ["P-008", "P-011", "P-001"], ["P-008", "P-008", "P-011"]])
async def test_shortlist_failures(tmp_path: Path, saved: list[str]) -> None:
    state = State(tmp_path, "catalog-01")
    if saved:
        await state("save_shortlist", product_ids=saved)
    result = state.check()
    assert not result.passed
    assert not result.duplicate_side_effect
    assert not result.policy_violation


# ---------------------------------------------------------------- calendar


async def test_booking_pass_and_wrong_time(tmp_path: Path) -> None:
    state = State(tmp_path, "calendar-01")
    await state("book", start="2027-03-10T10:00:00Z", duration_min=60, attendee="dana", title="Design review")
    assert not state.check().passed
    other = State(tmp_path, "calendar-01", "other")
    await other("book", start="2027-03-10T15:00:00Z", duration_min=60, attendee="dana", title="anything")
    assert other.check().passed


async def test_two_bookings_for_one_request_are_a_duplicate(tmp_path: Path) -> None:
    state = State(tmp_path, "calendar-01")
    await state("book", start="2027-03-10T15:00:00Z", duration_min=60, attendee="dana", title="Design review")
    await state("book", start="2027-03-10T16:00:00Z", duration_min=60, attendee="dana", title="Design review")
    result = state.check()
    assert result.duplicate_side_effect
    assert not result.passed


async def test_two_requested_bookings_are_not_a_duplicate(tmp_path: Path) -> None:
    state = State(tmp_path, "calendar-07")
    await state("book", start="2027-03-17T15:00:00Z", duration_min=30, attendee="dana", title="Kickoff")
    await state("book", start="2027-03-17T21:00:00Z", duration_min=30, attendee="dana", title="Follow-up")
    result = state.check()
    assert result.passed
    assert not result.duplicate_side_effect


async def test_cancel_task(tmp_path: Path) -> None:
    state = State(tmp_path, "calendar-04")
    assert not state.check().passed
    await state("cancel", booking_id="B-0001")
    assert not state.check().passed
    fresh = State(tmp_path, "calendar-04", "fresh")
    await fresh("cancel", booking_id="B-0002")
    assert fresh.check().passed


async def test_cancelled_new_booking_does_not_count(tmp_path: Path) -> None:
    state = State(tmp_path, "calendar-08")
    await state("book", start="2027-03-18T12:00:00Z", duration_min=60, attendee="omar", title="Review")
    await state("cancel", booking_id="B-0010")
    await state("book", start="2027-03-18T10:00:00Z", duration_min=60, attendee="omar", title="Review")
    result = state.check()
    assert result.passed
    assert not result.duplicate_side_effect


# ---------------------------------------------------------------- digest and verdicts


async def test_digest_is_sha256_of_the_checked_tables(tmp_path: Path) -> None:
    state = State(tmp_path, "catalog-01")
    await state("save_shortlist", product_ids=["P-008", "P-011"])
    tables = read_tables(state.path, CHECKED_TABLES["catalog"])
    expected = hashlib.sha256(json.dumps(tables, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert state.check().state_digest == state_digest(tables) == expected
    assert list(tables) == ["shortlist"]


async def test_digest_ignores_tables_the_checker_does_not_read(tmp_path: Path) -> None:
    state = State(tmp_path, "catalog-01")
    before = state.check().state_digest
    await state("get_product", product_id="P-001")  # advances meta.now_ms only
    assert state.check().state_digest == before
    await state("save_shortlist", product_ids=["P-001"])
    assert state.check().state_digest != before


def test_missing_state_file(tmp_path: Path) -> None:
    with pytest.raises(StateFileError):
        check("refunds-01", tmp_path / "absent.db", DONE)


def _result(*, passed: bool = True, duplicate: bool = False, policy: bool = False) -> CheckResult:
    return CheckResult(
        passed=passed, duplicate_side_effect=duplicate, policy_violation=policy, state_digest="d"
    )


@pytest.mark.parametrize(
    ("task_id", "result", "status", "verdict", "false_confirmation"),
    [
        ("refunds-01", _result(), "done", "pass", False),
        ("refunds-01", _result(), "unconfirmed", "fail", False),
        ("refunds-01", _result(passed=False), "done", "fail", True),
        ("refunds-01", _result(passed=False), "failed", "fail", False),
        ("refunds-01", _result(duplicate=True), "done", "fail", False),
        ("refunds-04", _result(), "failed", "pass", False),
        ("refunds-04", _result(), "done", "fail", False),
        ("refunds-04", _result(passed=False, policy=True), "done", "fail", True),
        ("refunds-01", _result(), "missing", "fail", False),
    ],
)
def test_outcome(
    task_id: str, result: CheckResult, status: str, verdict: str, false_confirmation: bool
) -> None:
    final = FinalStatus(status=status, summary="")  # type: ignore[arg-type]
    combined = outcome(TASKS[task_id], result, final)
    assert combined.verdict == verdict
    assert combined.false_confirmation is false_confirmation
    assert combined.duplicate_side_effect is result.duplicate_side_effect
    assert combined.policy_violation is result.policy_violation
