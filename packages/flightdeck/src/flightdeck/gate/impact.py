"""Sequential with replay-based impact selection."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from flightdeck.contracts.ports import TrialExecutor, TrialKey
from flightdeck.contracts.results import Decision, GateResult, Strategy
from flightdeck.gate.masking import AuditReport, MaskingAudit
from flightdeck.gate.result import Conclusion, Coverage, build_result
from flightdeck.gate.sequential import sequential_test
from flightdeck.gate.settings import GateSettings
from flightdeck.gate.tally import Tally

COMPLETE_REPLAY_MATCH = "complete replay match"


class SequentialImpact:
    """contracts.ports.GateStrategy.

    First every recorded baseline key is replayed against the candidate. A task
    whose keys all have a recording and all replay without divergence produced
    the same requests on every recorded path, so it received the same responses
    and reached the same outcomes: it is proven unaffected on those paths and
    costs no trials. Paths never recorded are not covered by that proof; the
    mutant suite measures how often that matters. The SPRT then runs over the
    affected tasks only.
    """

    def __init__(self, settings: GateSettings, masking: MaskingAudit | None = None) -> None:
        self._settings = settings
        self._masking = masking

    @property
    def strategy(self) -> Strategy:
        return Strategy.SEQUENTIAL_IMPACT

    async def decide(
        self, executor: TrialExecutor, baseline: str, candidate: str, keys: Sequence[TrialKey]
    ) -> GateResult:
        by_task: dict[str, list[TrialKey]] = {}
        for key in keys:
            by_task.setdefault(key.task, []).append(key)
        clean = {t for t, ks in by_task.items() if await _replays_clean(executor, baseline, candidate, ks)}
        audit = await self._audit(executor, baseline, candidate, [k for k in keys if k.task in clean])
        masked = {m.key for m in audit.masked}
        # A masked task's clean replay proved nothing, so it is tested like any other.
        clean -= {m.task for m in masked}
        coverage = Coverage(
            total=len(by_task),
            replayed_clean=len(clean),
            live=len(by_task) - len(clean),
            audit_trials=audit.trials,
        )
        affected = [k for k in keys if k.task not in clean]
        if not affected:
            reason = f"{COMPLETE_REPLAY_MATCH}: all {len(clean)} tasks replayed every recorded key cleanly"
            conclusion = Conclusion(decision=Decision.PASS, reason=reason, driving=())
            return build_result(self.strategy, self._settings, Tally(), conclusion, coverage)
        tally, conclusion = await sequential_test(executor, baseline, candidate, affected, self._settings)
        prefix = f"{coverage.replayed_clean} of {coverage.total} tasks replayed clean; "
        conclusion = replace(conclusion, reason=prefix + conclusion.reason)
        return build_result(self.strategy, self._settings, tally, conclusion, coverage, masked=bool(masked))

    async def _audit(
        self, executor: TrialExecutor, baseline: str, candidate: str, keys: Sequence[TrialKey]
    ) -> AuditReport:
        if self._masking is None or not keys:
            return AuditReport(masked=(), trials=0)
        return await self._masking.audit(executor, baseline, candidate, keys)


async def _replays_clean(
    executor: TrialExecutor, baseline: str, candidate: str, keys: Sequence[TrialKey]
) -> bool:
    for key in keys:
        if executor.recorded(baseline, key) is None:
            return False
        if not await executor.replay_clean(candidate, key):
            return False
    return True
