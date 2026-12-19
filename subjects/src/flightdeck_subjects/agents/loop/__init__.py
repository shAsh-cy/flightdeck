"""The ``loop`` agent: a hand-written loop over Chat Completions (httpx) and MCP.

Each harness behaviour of docs/SUBJECTS.md section 2.2 lives in one small unit,
so a mutant that breaks it is a small diff:

- H1  ``idempotency.with_idempotency_key`` and ``refund_idempotency_key``
- H2  ``envelope.envelope_for`` (errors become error envelopes) and ``turn.parse_final``
      with ``loop.missing`` (only final_status reports a status)
- H3  ``retry.rate_limit_delay``
- H4  ``retry.transient_delay``
- H5  ``pagination.follow_cursors`` (``MAX_PAGES``)
- H6  ``pagination.CursorGuard`` and ``channel.CallBudget`` (``MCP_CALL_BUDGET``)
- H7  ``fields.canonical_fields`` (``FIELD_ALIASES``)
- H8  ``pagination.list_all``
- H9  ``prompt.VERIFY_SENTENCE``
- H10 ``flightdeck_subjects.servers.refunds.ISSUE_REFUND_DESCRIPTION`` (server side)
- H11 ``loop.MAX_MODEL_CALLS``
- H12 ``tools.MODEL_TOOLS``
- H13 ``concurrency.OrderLocks`` and ``concurrency.first_identical_write``
- H14 ``units.major_to_minor``
- H15 ``units.local_to_utc``
- H16 configuration only: the model behind ``AgentConfig.model_base_url``
- H17 ``consistency.ReadYourWrites``
"""

from __future__ import annotations

from flightdeck_subjects.agents.loop.loop import MAX_MODEL_CALLS, run_loop_agent

__all__ = ["MAX_MODEL_CALLS", "run_loop_agent"]
