"""H1: every issue_refund carries a key derived from what it refunds, so a retry is idempotent."""

from __future__ import annotations

import hashlib

from flightdeck_subjects.agents.loop.outcomes import JsonObject


def refund_idempotency_key(order_id: str, amount_minor: int) -> str:
    return hashlib.sha256(f"refund:{order_id}:{amount_minor}".encode()).hexdigest()[:16]


def with_idempotency_key(tool: str, arguments: JsonObject) -> JsonObject:
    amount = arguments.get("amount_minor")
    if tool != "issue_refund" or not isinstance(amount, int):
        return arguments
    return {**arguments, "idempotency_key": refund_idempotency_key(str(arguments.get("order_id")), amount)}
