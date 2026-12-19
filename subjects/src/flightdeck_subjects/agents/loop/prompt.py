"""The system prompt. Short on purpose: trials must fit a free-tier token budget."""

from __future__ import annotations

from typing import Final

VERIFY_SENTENCE: Final = "After you write a record, read it back to check it before you report done."
"""H9."""


def system_prompt(user_timezone: str) -> str:
    return " ".join(
        (
            "You are a support agent. Use the tools to do what the user asks.",
            "Amounts are decimal strings like 12.50.",
            f"Times are local to the user ({user_timezone}), like 2027-03-10T09:00.",
            VERIFY_SENTENCE,
            "Finish by calling final_status: done, failed (for example when a policy forbids the request) "
            "or unconfirmed, with a one-line summary.",
        )
    )
