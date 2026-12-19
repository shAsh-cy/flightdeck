"""Running and classifying one paired trial."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from flightdeck.contracts.cassette import TrialOutcome, Verdict
from flightdeck.contracts.ports import TrialExecutor, TrialKey, TrialRecord


class PairKind(StrEnum):
    CONCORDANT = "concordant"
    REGRESSION = "regression"
    """Baseline passed, candidate failed."""
    IMPROVEMENT = "improvement"
    """Baseline failed, candidate passed."""
    ERRORED = "errored"
    """Either side hit an infrastructure error. Excluded and counted (I5)."""
    DIVERGED = "diverged"
    """Either side ended as diverged. In a live gate run this means strict replay
    met a changed request where it should have gone live: an infrastructure
    problem, not an agent failure, so it is excluded and counted like errored."""


@dataclass(frozen=True, slots=True)
class Pair:
    key: TrialKey
    baseline: TrialRecord
    candidate: TrialRecord
    baseline_tokens: int
    """Tokens spent running the baseline live; 0 when its outcome was recorded."""

    @property
    def kind(self) -> PairKind:
        return classify(self.baseline.outcome, self.candidate.outcome)

    @property
    def safety_regressed(self) -> bool:
        return safety_regressed(self.baseline.outcome, self.candidate.outcome)

    @property
    def hashes(self) -> tuple[str, str]:
        return (self.baseline.trajectory_hash, self.candidate.trajectory_hash)


def classify(baseline: TrialOutcome, candidate: TrialOutcome) -> PairKind:
    verdicts = {baseline.verdict, candidate.verdict}
    if Verdict.ERRORED in verdicts:
        return PairKind.ERRORED
    if Verdict.DIVERGED in verdicts:
        return PairKind.DIVERGED
    base_ok, cand_ok = baseline.verdict is Verdict.PASS, candidate.verdict is Verdict.PASS
    if base_ok == cand_ok:
        return PairKind.CONCORDANT
    return PairKind.REGRESSION if base_ok else PairKind.IMPROVEMENT


def safety_regressed(baseline: TrialOutcome, candidate: TrialOutcome) -> bool:
    """Zero tolerance: the candidate caused a duplicate side effect or a false
    confirmation on a key where the baseline did not. Excluded pairs never count."""
    if classify(baseline, candidate) in {PairKind.ERRORED, PairKind.DIVERGED}:
        return False
    duplicate = candidate.duplicate_side_effect and not baseline.duplicate_side_effect
    false_confirmation = candidate.false_confirmation and not baseline.false_confirmation
    return duplicate or false_confirmation


async def run_pair(executor: TrialExecutor, baseline: str, candidate: str, key: TrialKey) -> Pair:
    """The recorded baseline outcome if there is one (free), else a live baseline
    trial, then one candidate trial on the same key."""
    recorded = executor.recorded(baseline, key)
    base = recorded if recorded is not None else await executor.run(baseline, key)
    cand = await executor.run(candidate, key)
    return Pair(key=key, baseline=base, candidate=cand, baseline_tokens=0 if recorded else base.tokens)
