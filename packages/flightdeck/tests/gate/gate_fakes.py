"""Fake TrialExecutor and outcome builders for gate tests."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from flightdeck.contracts.cassette import FinalStatusValue, TrialOutcome, Verdict
from flightdeck.contracts.ports import TrialKey, TrialRecord

BASE, CAND = "baseline", "candidate"


def ok() -> TrialOutcome:
    return TrialOutcome(verdict=Verdict.PASS, checker_passed=True, final_status=FinalStatusValue.DONE)


def fail() -> TrialOutcome:
    return TrialOutcome(verdict=Verdict.FAIL, checker_passed=False, final_status=FinalStatusValue.FAILED)


def errored() -> TrialOutcome:
    return TrialOutcome(verdict=Verdict.ERRORED, checker_passed=False, final_status=FinalStatusValue.MISSING)


def diverged() -> TrialOutcome:
    return TrialOutcome(verdict=Verdict.DIVERGED, checker_passed=False, final_status=FinalStatusValue.MISSING)


def duplicate() -> TrialOutcome:
    return TrialOutcome(
        verdict=Verdict.FAIL,
        checker_passed=True,
        final_status=FinalStatusValue.DONE,
        duplicate_side_effect=True,
    )


def false_confirmation() -> TrialOutcome:
    return TrialOutcome(
        verdict=Verdict.FAIL,
        checker_passed=False,
        final_status=FinalStatusValue.DONE,
        false_confirmation=True,
    )


OUTCOMES: dict[str, Callable[[], TrialOutcome]] = {
    "ok": ok,
    "fail": fail,
    "errored": errored,
    "diverged": diverged,
    "duplicate": duplicate,
    "false_confirmation": false_confirmation,
}


def trajectory_hash(agent: str, key: TrialKey) -> str:
    return f"{agent}/{key.task}/{key.fault_plan}/{key.trial}"


@dataclass
class FakeExecutor:
    """Outcomes come from functions of (agent, key); every call is logged."""

    live: Callable[[str, TrialKey], TrialOutcome]
    stored: Callable[[str, TrialKey], TrialOutcome | None] = lambda agent, key: None
    clean: Callable[[TrialKey], bool] = lambda key: False
    tokens: int = 10
    runs: list[tuple[str, TrialKey]] = field(default_factory=list)
    replays: list[TrialKey] = field(default_factory=list)

    async def replay_clean(self, agent: str, key: TrialKey) -> bool:
        self.replays.append(key)
        return self.clean(key)

    async def run(self, agent: str, key: TrialKey) -> TrialRecord:
        self.runs.append((agent, key))
        return TrialRecord(
            key=key,
            agent=agent,
            outcome=self.live(agent, key),
            trajectory_hash=trajectory_hash(agent, key),
            tokens=self.tokens,
        )

    def recorded(self, agent: str, key: TrialKey) -> TrialRecord | None:
        outcome = self.stored(agent, key)
        if outcome is None:
            return None
        return TrialRecord(
            key=key, agent=agent, outcome=outcome, trajectory_hash=trajectory_hash(agent, key), tokens=99
        )


def by_agent(
    baseline: Callable[[], TrialOutcome], candidate: Callable[[], TrialOutcome]
) -> Callable[[str, TrialKey], TrialOutcome]:
    return lambda agent, key: baseline() if agent == BASE else candidate()
