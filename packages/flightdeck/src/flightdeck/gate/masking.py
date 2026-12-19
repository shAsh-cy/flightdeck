"""Masking audit: does a clean replay ever hide a changed trajectory?

Impact selection skips a task when the candidate replays every recorded baseline
trajectory without divergence. That is sound only if replay never serves a
recorded response to a request that differs from the recording (I1). The audit
tests it directly: it runs the candidate live on the skipped keys and compares
the trajectory hash with the recorded baseline's. With the deterministic
simulated model and deterministic tool servers (I7), a clean replay must
reproduce the hash exactly; any difference is a masked change.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from flightdeck.contracts.cassette import Verdict
from flightdeck.contracts.ports import TrialExecutor, TrialKey, TrialRecord


class LiveTrialRunner(Protocol):
    """Runs a trial fully live, never answering from a cassette. Provided by the runner."""

    async def run_live(self, agent: str, key: TrialKey) -> TrialRecord: ...


@dataclass(frozen=True, slots=True)
class MaskedChange:
    key: TrialKey
    recorded_hash: str
    live_hash: str


@dataclass(frozen=True, slots=True)
class AuditReport:
    masked: tuple[MaskedChange, ...]
    trials: int
    """Live candidate trials the audit ran."""


@dataclass(frozen=True, slots=True)
class MaskingAudit:
    live: LiveTrialRunner

    async def audit(
        self, executor: TrialExecutor, baseline: str, candidate: str, keys: Sequence[TrialKey]
    ) -> AuditReport:
        """Masked changes among ``keys``. Keys without a recording, and live runs that
        errored (infrastructure, I5), cannot be compared and are skipped."""
        found: list[MaskedChange] = []
        trials = 0
        for key in keys:
            recorded = executor.recorded(baseline, key)
            if recorded is None:
                continue
            live = await self.live.run_live(candidate, key)
            trials += 1
            if live.outcome.verdict is Verdict.ERRORED:
                continue
            if live.trajectory_hash != recorded.trajectory_hash:
                found.append(
                    MaskedChange(
                        key=key, recorded_hash=recorded.trajectory_hash, live_hash=live.trajectory_hash
                    )
                )
        return AuditReport(masked=tuple(found), trials=trials)
