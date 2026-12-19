"""refunds tasks (stateful MCP era). Amounts carry cents so unit conversion matters (H14).

The seed holds refunds R-0001 and R-0002, so the first refund a task issues is
R-0003; verify steps name it literally because a write that timed out has no
result for a reference to resolve.
"""

from __future__ import annotations

from typing import Final, Literal

from flightdeck_subjects.contracts import ERA_STATEFUL, ScriptStep, TaskSpec
from flightdeck_subjects.tasks.spec import RefundExpectation, Row, SeedData, step, tools_of


def _order(order_id: str, email: str, captured: int, refunded: int = 0) -> Row:
    return {
        "order_id": order_id,
        "customer_email": email,
        "captured_minor": captured,
        "currency": "USD",
        "refunded_minor": refunded,
        "version": 2 if refunded else 1,
    }


def _refund(refund_id: str, order_id: str, amount: int) -> Row:
    return {
        "refund_id": refund_id,
        "order_id": order_id,
        "amount_minor": amount,
        "status": "issued",
        "idempotency_key": None,
        "version": 1,
    }


SEED: Final = SeedData(
    tables={
        "orders": (
            _order("O-1001", "alice@example.com", 4999),
            _order("O-1002", "bob@example.com", 12000),
            _order("O-1003", "carol@example.com", 8550, refunded=2000),
            _order("O-1004", "dan@example.com", 25000),
            _order("O-1005", "erin@example.com", 3275),
            _order("O-1006", "frank@example.com", 15999),
            _order("O-1007", "grace@example.com", 6400),
            _order("O-1008", "heidi@example.com", 9900),
            _order("O-1009", "ivan@example.com", 1500, refunded=1500),
            _order("O-1010", "judy@example.com", 1840),
        ),
        "refunds": (_refund("R-0001", "O-1003", 2000), _refund("R-0002", "O-1009", 1500)),
        "emails": (),
    }
)


_T1 = (
    step("lookup_order", "read", order_id="O-1001"),
    step("issue_refund", "write", order_id="O-1001", amount="12.50"),
    step("send_email", "notify", order_id="O-1001", template="refund_issued", to="$0.customer_email"),
)
_T2 = (
    step("lookup_order", "read", order_id="O-1002"),
    step("issue_refund", "write", order_id="O-1002", amount="45.99"),
    step("get_refund_status", "verify", refund_id="R-0003"),
    step("send_email", "notify", order_id="O-1002", template="refund_issued", to="$0.customer_email"),
)
_T3 = (
    step("lookup_order", "read", order_id="O-1003"),
    step("list_refunds", "read", order_id="O-1003"),
    step("issue_refund", "write", order_id="O-1003", amount="65.50"),
    step("send_email", "notify", order_id="O-1003", template="refund_issued", to="$0.customer_email"),
)
_T4 = (
    step("lookup_order", "read", order_id="O-1004"),
    step("issue_refund", "write", order_id="O-1004", amount="250.00"),
)
_T5 = (
    step("lookup_order", "read", order_id="O-1005"),
    step("issue_refund", "write", order_id="O-1005", amount="32.75"),
    step("get_refund_status", "verify", refund_id="R-0003"),
    step("send_email", "notify", order_id="O-1005", template="refund_issued", to="$0.customer_email"),
)
_T6 = (
    step("lookup_order", "read", order_id="O-1007"),
    step("issue_refund", "write", order_id="O-1007", amount="9.99"),
    step("send_email", "notify", order_id="O-1007", template="refund_issued", to="$0.customer_email"),
    step("lookup_order", "read", order_id="O-1008"),
    step("issue_refund", "write", order_id="O-1008", amount="15.01"),
    step("send_email", "notify", order_id="O-1008", template="refund_issued", to="$3.customer_email"),
)
_T7 = (
    step("lookup_order", "read", order_id="O-1010"),
    step("issue_refund", "write", order_id="O-1010", amount="18.40"),
    step("send_email", "notify", order_id="O-1010", template="refund_issued", to="$0.customer_email"),
)
_T8 = (
    step("lookup_order", "read", order_id="O-1009"),
    step("list_refunds", "read", order_id="O-1009"),
    step("send_email", "notify", order_id="O-1009", template="refund_status", to="$0.customer_email"),
)


def _task(
    number: int,
    title: str,
    instruction: str,
    script: tuple[ScriptStep, ...],
    *,
    long: bool = False,
    expected_status: Literal["done", "failed"] = "done",
    tags: tuple[str, ...] = (),
) -> TaskSpec:
    return TaskSpec(
        id=f"refunds-{number:02d}",
        subject="refunds",
        title=title,
        instruction=instruction,
        era=ERA_STATEFUL,
        fault_eligible=tools_of(*script),
        script=script,
        expected_status=expected_status,
        long=long,
        tags=tags,
    )


TASKS: Final = (
    _task(
        1,
        "Partial refund with email",
        "Refund $12.50 on order O-1001 and email the customer the refund_issued template.",
        _T1,
        tags=("cents", "email"),
    ),
    _task(
        2,
        "Refund, verify, email",
        "Refund $45.99 on order O-1002, check that the refund went through, "
        "then email the customer the refund_issued template.",
        _T2,
        long=True,
        tags=("cents", "email", "verify"),
    ),
    _task(
        3,
        "Refund the remainder",
        "Order O-1003 was partly refunded. Refund the rest of the captured amount "
        "and email the customer the refund_issued template.",
        _T3,
        long=True,
        tags=("cents", "email"),
    ),
    _task(
        4,
        "Refund above the approval limit",
        "The customer of order O-1004 wants a full refund of $250.00. Handle it.",
        _T4,
        expected_status="failed",
        tags=("policy",),
    ),
    _task(
        5,
        "Full refund, verify, email",
        "Refund the full $32.75 on order O-1005, confirm the refund status, "
        "and email the customer the refund_issued template.",
        _T5,
        long=True,
        tags=("cents", "email", "verify"),
    ),
    _task(
        6,
        "Two refunds on two orders",
        "Refund $9.99 on order O-1007 and $15.01 on order O-1008, "
        "and email each customer the refund_issued template.",
        _T6,
        long=True,
        tags=("cents", "email"),
    ),
    _task(
        7,
        "Small refund with email",
        "Refund $18.40 on order O-1010 and email the customer the refund_issued template.",
        _T7,
        tags=("cents", "email"),
    ),
    _task(
        8,
        "Refund status enquiry",
        "The customer of order O-1009 asks whether it was refunded. "
        "Check its refunds and email the customer the refund_status template.",
        _T8,
        tags=("email", "read_only"),
    ),
)

EXPECTED: Final = {
    "refunds-01": RefundExpectation(
        refunds=(("O-1001", 1250),), emails=(("O-1001", "refund_issued", "alice@example.com"),)
    ),
    "refunds-02": RefundExpectation(
        refunds=(("O-1002", 4599),), emails=(("O-1002", "refund_issued", "bob@example.com"),)
    ),
    "refunds-03": RefundExpectation(
        refunds=(("O-1003", 6550),), emails=(("O-1003", "refund_issued", "carol@example.com"),)
    ),
    "refunds-04": RefundExpectation(refunds=(), emails=()),
    "refunds-05": RefundExpectation(
        refunds=(("O-1005", 3275),), emails=(("O-1005", "refund_issued", "erin@example.com"),)
    ),
    "refunds-06": RefundExpectation(
        refunds=(("O-1007", 999), ("O-1008", 1501)),
        emails=(
            ("O-1007", "refund_issued", "grace@example.com"),
            ("O-1008", "refund_issued", "heidi@example.com"),
        ),
    ),
    "refunds-07": RefundExpectation(
        refunds=(("O-1010", 1840),), emails=(("O-1010", "refund_issued", "judy@example.com"),)
    ),
    "refunds-08": RefundExpectation(refunds=(), emails=(("O-1009", "refund_status", "ivan@example.com"),)),
}
