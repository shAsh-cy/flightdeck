"""The seeded fault schedule: a pure function from coordinates to a fault (I3, ADR 0004)."""

from __future__ import annotations

from typing import Protocol

from flightdeck.canonical.seeds import uniform
from flightdeck.contracts.faultplan import FaultPlan, FaultRule, Persistence
from flightdeck.contracts.ports import FaultSchedule
from flightdeck_core.types import Channel, InjectedFault

__all__ = ["RuleSchedule", "SeededSchedule", "persistence_allows"]


class RuleSchedule(FaultSchedule, Protocol):
    """A FaultSchedule that also tells the stage how a fired rule persists.

    Permanent persistence needs state across requests, which a pure schedule
    cannot hold; the stage keeps it and asks the schedule which rules need it.
    """

    def persistence(self, rule: int) -> Persistence: ...


def persistence_allows(rule: FaultRule, attempt: int) -> bool:
    """Whether ``rule`` may fire on this attempt, decided from the attempt alone."""
    match rule.persistence:
        case Persistence.TRANSIENT:
            return attempt == 0
        case Persistence.INTERMITTENT:
            return attempt % rule.period == 0
        case Persistence.PERMANENT:
            return True


class SeededSchedule:
    """Decides faults for one trial from (plan, seed, subject, task, trial) and the
    per-request coordinates. Holds no mutable state, so the order in which requests
    are asked about cannot change any answer.

    The constructor matches ports.FaultScheduleFactory, so the class itself is a factory.
    """

    __slots__ = ("_plan", "_prefix")

    def __init__(
        self, plan: FaultPlan, plan_hash: str, *, seed: int, subject: str, task: str, trial: int
    ) -> None:
        self._plan = plan
        self._prefix = (plan_hash, seed, subject, task, trial)

    def decide(
        self, *, channel: Channel, target: str, ordinal: int, attempt: int, eligible: bool
    ) -> InjectedFault | None:
        """The first rule in file order that matches and whose draw is below its probability."""
        if not eligible:
            return None
        for index, rule in enumerate(self._plan.rules):
            if not self._matches(rule, channel, target, attempt):
                continue
            draw = uniform(*self._prefix, channel.value, target, ordinal, attempt, f"rule:{index}")
            if draw < rule.probability:
                return InjectedFault(
                    operator=rule.operator,
                    channel=channel,
                    target=target,
                    params=dict(rule.params),
                    rule=index,
                    ordinal=ordinal,
                    attempt=attempt,
                    draw=draw,
                )
        return None

    def persistence(self, rule: int) -> Persistence:
        return self._plan.rules[rule].persistence

    @staticmethod
    def _matches(rule: FaultRule, channel: Channel, target: str, attempt: int) -> bool:
        return (
            rule.channel == channel
            and rule.target in ("*", target)
            and rule.probability > 0.0
            and persistence_allows(rule, attempt)
        )
