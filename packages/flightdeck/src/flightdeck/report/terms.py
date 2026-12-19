"""Subject vocabulary for narration (docs/SUBJECTS.md section 1).

Narration counts side effects by the write tools that cause them and names
them the way each subject does: refunds per order, bookings per request.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True, slots=True)
class Effect:
    noun: str
    plural: str
    unit: str
    """What one logical action is about: "2 refunds for 1 order"."""

    def count(self, effects: int, actions: int) -> str:
        noun = self.noun if effects == 1 else self.plural
        return f"{effects} {noun} for {actions} {self.unit}{'' if actions == 1 else 's'}"


WRITE_TOOLS: Final[dict[str, Effect]] = {
    "issue_refund": Effect("refund", "refunds", "order"),
    "send_email": Effect("email", "emails", "notification"),
    "book": Effect("booking", "bookings", "request"),
    "save_shortlist": Effect("shortlist", "shortlists", "request"),
}
"""Tools whose successful calls each leave one side effect."""

SUBJECT_EFFECTS: Final[dict[str, Effect]] = {
    "refunds": WRITE_TOOLS["issue_refund"],
    "calendar": WRITE_TOOLS["book"],
    "catalog": WRITE_TOOLS["save_shortlist"],
}
"""The main side effect of each subject, used when the checker reports counts."""

IDEMPOTENT_TOOLS: Final[frozenset[str]] = frozenset({"issue_refund"})
"""Tools that take an idempotency key (behaviour H1)."""

IDEMPOTENCY_KEY: Final[str] = "idempotency_key"
CURSOR: Final[str] = "cursor"
