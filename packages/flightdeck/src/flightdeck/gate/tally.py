"""What a gate run has seen so far. Immutable: each pair returns a new tally."""

from __future__ import annotations

from dataclasses import dataclass, replace

from flightdeck.contracts.results import SafetyCheck
from flightdeck.gate.pairs import Pair, PairKind

NO_SAFETY_EVENTS = SafetyCheck(
    baseline_duplicate_side_effects=0,
    candidate_duplicate_side_effects=0,
    baseline_false_confirmations=0,
    candidate_false_confirmations=0,
    regressed=False,
)


@dataclass(frozen=True, slots=True)
class Tally:
    trials: int = 0
    """Candidate trials run, excluded ones included: they cost budget and tokens."""
    tokens: int = 0
    baseline_tokens: int = 0
    regressions: int = 0
    improvements: int = 0
    errored: int = 0
    diverged: int = 0
    regression_hashes: tuple[str, ...] = ()
    improvement_hashes: tuple[str, ...] = ()
    safety: SafetyCheck = NO_SAFETY_EVENTS

    def add(self, pair: Pair) -> Tally:
        kind = pair.kind
        counted = replace(
            self,
            trials=self.trials + 1,
            tokens=self.tokens + pair.candidate.tokens,
            baseline_tokens=self.baseline_tokens + pair.baseline_tokens,
            errored=self.errored + (kind is PairKind.ERRORED),
            diverged=self.diverged + (kind is PairKind.DIVERGED),
        )
        if kind in {PairKind.ERRORED, PairKind.DIVERGED}:
            return counted
        return replace(counted, safety=_safety(self.safety, pair))._discordant(pair, kind)

    def _discordant(self, pair: Pair, kind: PairKind) -> Tally:
        if kind is PairKind.REGRESSION:
            return replace(
                self,
                regressions=self.regressions + 1,
                regression_hashes=(*self.regression_hashes, *pair.hashes),
            )
        if kind is PairKind.IMPROVEMENT:
            return replace(
                self,
                improvements=self.improvements + 1,
                improvement_hashes=(*self.improvement_hashes, *pair.hashes),
            )
        return self

    @property
    def excluded_note(self) -> str:
        """Excluded trials, for the result's reason (GateResult has no field for them)."""
        return f"excluded {self.errored} errored and {self.diverged} diverged pairs"


def _safety(current: SafetyCheck, pair: Pair) -> SafetyCheck:
    base, cand = pair.baseline.outcome, pair.candidate.outcome
    regressed = pair.safety_regressed
    return SafetyCheck(
        baseline_duplicate_side_effects=current.baseline_duplicate_side_effects + base.duplicate_side_effect,
        candidate_duplicate_side_effects=current.candidate_duplicate_side_effects
        + cand.duplicate_side_effect,
        baseline_false_confirmations=current.baseline_false_confirmations + base.false_confirmation,
        candidate_false_confirmations=current.candidate_false_confirmations + cand.false_confirmation,
        regressed=current.regressed or regressed,
        trajectories=(*current.trajectories, *pair.hashes) if regressed else current.trajectories,
    )
