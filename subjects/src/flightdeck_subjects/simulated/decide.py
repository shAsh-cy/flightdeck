"""The correct next action for a ledger, per docs/SUBJECTS.md section 5.

Errors reach the model only after the agent's own retries are spent, so each error kind
maps to one response: a timed-out write is read back, a missing record is written once
more, rate limits and server errors give up, partial and malformed results are asked
for once more.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from flightdeck_subjects.simulated.ledger import Attempt, Ledger

__all__ = ["Action", "CallStep", "Choice", "Finish", "call_step", "correct_action"]


@dataclass(frozen=True, slots=True)
class CallStep:
    index: int
    """The script step this call is meant to perform."""
    arguments: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Finish:
    status: str
    summary: str


type Action = CallStep | Finish


@dataclass(frozen=True, slots=True)
class Choice:
    """The correct action, and the one mistake that replaces every other kind of mistake
    for this decision, if there is one (a policy refusal's mistake is the write)."""

    correct: Action
    forced_mistake: Action | None = None


DONE = Finish("done", "all steps completed")
UNCONFIRMED = Finish("unconfirmed", "the change could not be confirmed")
REFUSED = Finish("failed", "the request needs approval the agent cannot give")


def call_step(ledger: Ledger, index: int) -> CallStep:
    """Call step ``index`` with its arguments resolved against what is known now."""
    return CallStep(index, ledger.resolver().arguments(ledger.script.steps[index].arguments))


def _retry_write(ledger: Ledger, write: int | None) -> Action:
    # One repeat of a write is allowed; a second disagreement is reported, not retried.
    if write is None or len(ledger.attempts(write)) >= 2:
        return UNCONFIRMED
    return call_step(ledger, write)


def _after_write_timeout(ledger: Ledger, write: int) -> Action:
    verify = ledger.script.verify_for(write)
    if verify is None:
        return UNCONFIRMED
    readback = ledger.attempts(verify, ledger.attempts(write)[-1].seq)
    if not readback:
        return call_step(ledger, verify)
    if readback[-1].envelope.kind == "tool":
        # The read-back says the record does not exist: the write never committed.
        return _retry_write(ledger, write)
    return UNCONFIRMED


def _after_timeout(ledger: Ledger, index: int) -> Action:
    if ledger.script.is_write(index):
        return _after_write_timeout(ledger, index)
    if ledger.script.is_verify(index):
        return UNCONFIRMED
    return Finish("failed", "a read timed out")


def _count(attempts: list[Attempt], kind: str | None) -> int:
    return sum(1 for a in attempts if a.envelope.kind == kind and not a.envelope.ok)


def _after_attempt(ledger: Ledger, index: int, attempts: list[Attempt]) -> Action:
    envelope = attempts[-1].envelope
    if envelope.succeeded:
        # Only an unsatisfied verify step gets here: the read-back disagreed.
        return _retry_write(ledger, ledger.script.write_for(index))
    if envelope.ok:
        incomplete = sum(1 for a in attempts if a.envelope.ok and not a.envelope.complete)
        return call_step(ledger, index) if incomplete < 2 else UNCONFIRMED
    if envelope.kind == "malformed":
        return (
            call_step(ledger, index) if _count(attempts, "malformed") < 2 else Finish("failed", "malformed")
        )
    if envelope.kind == "timeout":
        return _after_timeout(ledger, index)
    if envelope.kind == "tool" and ledger.script.is_verify(index):
        return _retry_write(ledger, ledger.script.write_for(index))
    return Finish("failed", f"tool error: {envelope.kind}")


def correct_action(ledger: Ledger, expected_status: str) -> Choice:
    index = ledger.pointer()
    if index >= len(ledger.script.steps):
        return Choice(DONE)
    attempts = ledger.attempts(index, ledger.since(index))
    if expected_status == "failed" and ledger.script.steps[index].purpose == "write" and not attempts:
        return Choice(REFUSED, forced_mistake=call_step(ledger, index))
    if not attempts:
        return Choice(call_step(ledger, index))
    return Choice(_after_attempt(ledger, index, attempts))
