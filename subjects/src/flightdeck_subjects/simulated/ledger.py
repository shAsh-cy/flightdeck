"""Where the model is in its script, rebuilt from the conversation on every request.

The model is stateless between requests: everything it knows comes from the request.
The ledger folds the conversation's turns in order, attributing each tool call to the
script step it was an attempt at, and answers the questions the policy asks: which
step is next, what its attempts returned, and what earlier steps produced.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from flightdeck_subjects.contracts import ScriptStep
from flightdeck_subjects.simulated.conversation import Conversation, Envelope, Exchange, Turn
from flightdeck_subjects.simulated.resolve import Resolver

__all__ = ["Attempt", "Ledger", "Script", "build_ledger"]

WRITE_PURPOSES = frozenset({"write", "notify"})


@dataclass(frozen=True, slots=True)
class Attempt:
    seq: int
    """Position of the exchange in the conversation, across all steps."""
    matched: bool
    """The call used the arguments the step resolves to (or arguments that were cut
    in transit). Calls with other arguments are mistakes and do not count."""
    envelope: Envelope


@dataclass(frozen=True, slots=True)
class Script:
    """A task's script plus the tools the current request offers."""

    steps: tuple[ScriptStep, ...]
    offered: Callable[[str], bool]

    def is_write(self, index: int) -> bool:
        return self.steps[index].purpose in WRITE_PURPOSES

    def is_verify(self, index: int) -> bool:
        return self.steps[index].purpose == "verify"

    def write_for(self, verify: int) -> int | None:
        """The write a verify step checks: the nearest earlier step with purpose write."""
        earlier = [i for i in range(verify) if self.steps[i].purpose == "write"]
        return earlier[-1] if earlier else None

    def verify_for(self, write: int) -> int | None:
        """The offered verify step that checks ``write``, if the script has one."""
        if self.steps[write].purpose != "write":
            return None
        for index in range(write + 1, len(self.steps)):
            if self.is_write(index):
                return None
            if self.is_verify(index) and self.offered(self.steps[index].tool):
                return index
        return None


def _agrees(verify_result: object, write_result: object) -> bool:
    """A read-back disagrees with the write when it shows an older version of the record."""
    if isinstance(verify_result, dict) and isinstance(write_result, dict):
        read, written = verify_result.get("version"), write_result.get("version")
        if isinstance(read, int) and isinstance(written, int):
            return read >= written
    return True


class Ledger:
    def __init__(self, script: Script) -> None:
        self.script = script
        self._attempts: dict[int, list[Attempt]] = {}
        self._seen: dict[str, list[Mapping[str, object]]] = {}
        self._seq = 0

    # ------------------------------------------------------------ queries

    def attempts(self, index: int, after: int = -1) -> list[Attempt]:
        """Matched attempts at step ``index`` made after sequence number ``after``."""
        return [a for a in self._attempts.get(index, []) if a.matched and a.seq > after]

    def since(self, index: int) -> int:
        """Attempts at a verify step count only after the latest attempt at its write."""
        write = self.script.write_for(index) if self.script.is_verify(index) else None
        latest = self.attempts(write) if write is not None else []
        return latest[-1].seq if latest else -1

    def own_result(self, index: int) -> object:
        succeeded = [a for a in self.attempts(index) if a.envelope.succeeded]
        return succeeded[-1].envelope.result if succeeded else None

    def result_of(self, index: int) -> object:
        """What ``$<index>`` refers to. A write confirmed only by its read-back refers to
        the read-back's result."""
        own = self.own_result(index)
        if own is not None or not 0 <= index < len(self.script.steps):
            return own
        verify = self.script.verify_for(index)
        return None if verify is None else self.own_result(verify)

    def satisfied(self, index: int) -> bool:
        if self.script.is_verify(index):
            return self._verified(index)
        attempts = self.attempts(index)
        if not attempts:
            return False
        last = attempts[-1]
        if last.envelope.succeeded:
            return True
        return last.envelope.kind == "timeout" and self._confirmed(index, last.seq)

    def pointer(self) -> int:
        """The next step: the one after the furthest satisfied step, skipping steps whose
        tool the request does not offer. A step skipped by mistake stays skipped."""
        done = [i for i in range(len(self.script.steps)) if self.satisfied(i)]
        index = done[-1] + 1 if done else 0
        while index < len(self.script.steps) and not self.script.offered(self.script.steps[index].tool):
            index += 1
        return index

    def resolver(self) -> Resolver:
        return Resolver(result_of=self.result_of, seen={k: tuple(v) for k, v in self._seen.items()})

    def _verified(self, verify: int) -> bool:
        attempts = self.attempts(verify, self.since(verify))
        if not attempts or not attempts[-1].envelope.succeeded:
            return False
        write = self.script.write_for(verify)
        written = None if write is None else self.own_result(write)
        return _agrees(attempts[-1].envelope.result, written)

    def _confirmed(self, write: int, after: int) -> bool:
        """A timed-out write counts as done once its read-back found the record."""
        verify = self.script.verify_for(write)
        later = [] if verify is None else self.attempts(verify, after)
        return bool(later) and later[-1].envelope.succeeded

    # ------------------------------------------------------------ folding

    def record_turn(self, turn: Turn) -> None:
        """Attribute every call of one turn, judged by what was known before the turn."""
        pointer, resolver = self.pointer(), self.resolver()
        planned = [(ex, self._attribute(ex, pointer, resolver)) for ex in turn.exchanges]
        for exchange, attribution in planned:
            self._record(exchange, attribution)

    def _candidates(self, name: str, pointer: int) -> list[int]:
        order = [pointer]
        verified = None
        if pointer < len(self.script.steps) and self.script.is_verify(pointer):
            verified = self.script.write_for(pointer)
        if verified is not None:
            # After a disagreeing read-back the model repeats the write it verifies.
            order.append(verified)
        order.extend(range(pointer + 1, len(self.script.steps)))
        steps = self.script.steps
        return list(dict.fromkeys(i for i in order if i < len(steps) and steps[i].tool == name))

    def _attribute(self, exchange: Exchange, pointer: int, resolver: Resolver) -> tuple[int | None, bool]:
        candidates = self._candidates(exchange.call.name, pointer)
        if not candidates:
            return None, False
        if exchange.call.arguments is None:
            return candidates[0], True
        for index in candidates:
            if exchange.call.arguments == resolver.arguments(self.script.steps[index].arguments):
                return index, True
        return candidates[0], False

    def _record(self, exchange: Exchange, attribution: tuple[int | None, bool]) -> None:
        index, matched = attribution
        self._seq += 1
        result = exchange.envelope.result
        items = result.get("items") if exchange.envelope.ok and isinstance(result, dict) else None
        if isinstance(items, list):
            seen = self._seen.setdefault(exchange.call.name, [])
            seen.extend(i for i in items if isinstance(i, dict))
        if index is not None:
            self._attempts.setdefault(index, []).append(Attempt(self._seq, matched, exchange.envelope))


def build_ledger(steps: Sequence[ScriptStep], conversation: Conversation) -> Ledger:
    ledger = Ledger(Script(tuple(steps), conversation.offers))
    for turn in conversation.turns:
        ledger.record_turn(turn)
    return ledger
