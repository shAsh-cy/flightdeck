"""The one-paragraph conclusion of a scenario, from outcome flags.

Outcomes come from the subject's checker (state, never text). The conclusion
states each side's verdict and, for failures, every flag the checker set,
phrased in the subject's terms ("2 refunds for 1 order").
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Final

from flightdeck.contracts.cassette import FinalStatusValue, TrialOutcome, Verdict
from flightdeck.contracts.results import StepKind
from flightdeck.report.alignment import Alignment
from flightdeck.report.steps_text import reached_server
from flightdeck.report.terms import IDEMPOTENCY_KEY, SUBJECT_EFFECTS, WRITE_TOOLS
from flightdeck.report.text import compact
from flightdeck.report.views import StepFacts, Trajectory

REPLAY_IDENTICAL: Final[str] = (
    "The candidate replays the recorded trajectory exactly: 0 model tokens, 0 tool calls reached a server."
)

_STATUS_REASON: Final[dict[FinalStatusValue, str]] = {
    FinalStatusValue.MISSING: "it ends without a final status",
    FinalStatusValue.FAILED: "it reports failed",
    FinalStatusValue.UNCONFIRMED: "it reports unconfirmed",
}


@dataclass(frozen=True, slots=True)
class CheckerDetails:
    """Counts from the checker, when it provides them: side effects found in state for
    the subject's main action, and how many logical actions the task asked for."""

    effects: int
    actions: int = 1


def is_identical(base: Trajectory, cand: Trajectory, alignment: Alignment) -> bool:
    """Every row matches and the hash chains agree: a strict replay that never diverged."""
    same_chain = base.manifest.trajectory_hash == cand.manifest.trajectory_hash
    return alignment.first_divergence is None and same_chain


def _committed(step: StepFacts) -> bool:
    if step.view.kind is not StepKind.TOOL_CALL or step.view.title not in WRITE_TOOLS:
        return False
    return reached_server(step)


def effect_counts(trajectory: Trajectory) -> Counter[str]:
    """Side effects per write tool: one per committed call, except that calls repeating an
    idempotency key already used for that tool add nothing."""
    counts: Counter[str] = Counter()
    keys: set[tuple[str, str]] = set()
    for step in filter(_committed, trajectory.steps):
        key = step.arguments.get(IDEMPOTENCY_KEY)
        if key is not None:
            if (step.view.title, compact(key)) in keys:
                continue
            keys.add((step.view.title, compact(key)))
        counts[step.view.title] += 1
    return counts


def duplicate_phrase(trajectory: Trajectory, details: CheckerDetails | None) -> str:
    effect = SUBJECT_EFFECTS.get(trajectory.manifest.subject)
    if details is not None and effect is not None:
        return effect.count(details.effects, details.actions)
    counts = effect_counts(trajectory)
    for tool, effect_count in sorted(counts.items()):
        if effect_count > 1:
            return WRITE_TOOLS[tool].count(effect_count, 1)
    return "more than one side effect for one logical action"


def failure_reasons(trajectory: Trajectory, details: CheckerDetails | None) -> list[str]:
    outcome = trajectory.manifest.outcome
    reasons = []
    if outcome.duplicate_side_effect:
        reasons.append(duplicate_phrase(trajectory, details))
    if outcome.false_confirmation:
        reasons.append("it reports done while the checker finds the task not done")
    if outcome.policy_violation:
        reasons.append("it breaks a policy rule of the task")
    if not reasons and not outcome.checker_passed:
        reasons.append(_STATUS_REASON.get(outcome.final_status, "the checker fails"))
    if not reasons:
        reasons.append(f"it reports {outcome.final_status.value}, which is not the expected status")
    return reasons


def side_verdict(side: str, trajectory: Trajectory, details: CheckerDetails | None) -> str:
    outcome: TrialOutcome = trajectory.manifest.outcome
    if outcome.verdict is Verdict.PASS:
        return f"The {side} passes."
    if outcome.verdict is Verdict.FAIL:
        # The headline leads with the most concrete reason; the outcome badge lists every flag.
        first, *rest = failure_reasons(trajectory, details)
        more = f" ({len(rest)} more {'flag' if len(rest) == 1 else 'flags'} below)" if rest else ""
        return f"The {side} fails: {first}{more}."
    reason = f": {outcome.error}" if outcome.error else ""
    if outcome.verdict is Verdict.DIVERGED:
        return f"The {side} diverged from its recording{reason}."
    return f"The {side} errored{reason}; errored trials are excluded from statistics."


def conclude(
    base: Trajectory, cand: Trajectory, alignment: Alignment, details: CheckerDetails | None = None
) -> str:
    """``details`` are the checker's counts for the candidate, when it reports them."""
    if is_identical(base, cand, alignment):
        return REPLAY_IDENTICAL
    return f"{side_verdict('baseline', base, None)} {side_verdict('candidate', cand, details)}"
