"""Reliability aggregation: trial rows to the ReliabilityReport (E4a, E4b).

Statistics are injected (StatsFns) so this module states what is computed over
which trials, and flightdeck.stats owns how. Rules applied here:

- Errored trials (I5) have no agent outcome: they are excluded from every
  statistic and counted per series. Diverged trials, which a live run never
  produces, are treated the same way.
- pass^k and pass@k at k use only tasks with at least k completed trials; the
  others are listed as excluded (I9).
- Plans ``clean`` and ``mixed-<pct>`` give the series and safety rows by fault
  rate; plans ``<channel>-<operator>-<pct>`` give heatmap cells by fault class,
  with retention against the same model's clean trials on the same tasks.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final, Protocol

import msgspec

from flightdeck.contracts.cassette import StepRecord, Verdict
from flightdeck.contracts.ports import IntervalLike
from flightdeck.contracts.results import (
    HeatCell,
    Interval,
    KPoint,
    NotRun,
    ReliabilityReport,
    ReliabilitySeries,
    RunStatus,
    SafetyRow,
)
from flightdeck.report.encoding import round4

K_MAX: Final[int] = 8
CLEAN: Final[str] = "clean"
_MIXED: Final = re.compile(r"^mixed-(\d+)$")
_SINGLE: Final = re.compile(r"^(tool|model)-([a-z_]+)-(\d+)$")
_COMPLETED: Final = frozenset({Verdict.PASS, Verdict.FAIL})

type Counts = Sequence[tuple[int, int]]
"""(passes, completed trials) per task."""


class TrialRow(msgspec.Struct, frozen=True, kw_only=True):
    """One trial, from a cassette manifest or a results/experiments line."""

    task: str
    fault_plan: str
    verdict: Verdict
    model: str
    provider: str
    simulated: bool
    duplicate_side_effect: bool = False
    false_confirmation: bool = False
    policy_violation: bool = False
    fired: bool | None = None
    """Whether the plan's fault was injected at least once; None when it is not known
    (only a cassette says so, and only a single-class plan has one fault to look for)."""
    status: RunStatus = RunStatus.MEASURED


class PassKFn(Protocol):
    """pass^k (unbiased estimator, task-level bootstrap) or pass@k over per-task counts."""

    def __call__(self, counts: Counts, k: int) -> IntervalLike: ...


class RetentionFn(Protocol):
    """Success under a fault divided by clean success; both count lists are in the same task order."""

    def __call__(self, fault: Counts, clean: Counts, fault_class: str) -> IntervalLike | None:
        """None when clean success is 0 and the ratio is undefined."""
        ...


@dataclass(frozen=True, slots=True)
class StatsFns:
    """Bound to flightdeck.stats in cli/compose.py."""

    pass_hat_k: PassKFn
    pass_at_k: PassKFn
    retention: RetentionFn


def interval(value: IntervalLike) -> Interval:
    return Interval(estimate=round4(value.estimate), lo=round4(value.lo), hi=round4(value.hi))


def fault_rate(plan: str) -> float | None:
    """0 for clean, the percentage for mixed-<pct>, None for other plans."""
    if plan == CLEAN:
        return 0.0
    match = _MIXED.match(plan)
    return int(match.group(1)) / 100 if match else None


def fault_class(plan: str) -> str | None:
    """``tool:rate_limit`` for ``tool-rate_limit-30``; None for other plans."""
    match = _SINGLE.match(plan)
    return f"{match.group(1)}:{match.group(2)}" if match else None


def fault_fired(plan: str, steps: Iterable[StepRecord]) -> bool | None:
    """Whether a single-class plan's operator was applied to any step; None for other plans."""
    match = _SINGLE.match(plan)
    if match is None:
        return None
    channel, operator = match.group(1), match.group(2)
    return any(f.operator == operator and f.channel == channel for step in steps for f in step.faults)


def _fired_trials(rows: Iterable[TrialRow]) -> int | msgspec.UnsetType:
    """Completed trials in which the fault was applied; unset when any trial cannot say."""
    fired = [row.fired for row in rows if row.verdict in _COMPLETED]
    return msgspec.UNSET if None in fired else sum(map(bool, fired))


def task_counts(rows: Iterable[TrialRow]) -> dict[str, tuple[int, int]]:
    """Per task (passes, completed), in task order; errored and diverged rows are skipped."""
    counts: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for row in rows:
        if row.verdict in _COMPLETED:
            counts[row.task][0] += row.verdict is Verdict.PASS
            counts[row.task][1] += 1
    return {task: (c[0], c[1]) for task, c in sorted(counts.items())}


def k_points(counts: dict[str, tuple[int, int]], estimator: PassKFn) -> tuple[KPoint, ...]:
    points = []
    for k in range(1, K_MAX + 1):
        kept = [count for count in counts.values() if count[1] >= k]
        if not kept:
            break
        excluded = tuple(task for task, count in counts.items() if count[1] < k)
        points.append(
            KPoint(k=k, interval=interval(estimator(kept, k)), n_tasks=len(kept), excluded_tasks=excluded)
        )
    return tuple(points)


@dataclass(frozen=True, slots=True, order=True)
class _Who:
    provider: str
    model: str
    simulated: bool


def _who(row: TrialRow) -> _Who:
    return _Who(provider=row.provider, model=row.model, simulated=row.simulated)


def series_command(provider: str, model: str) -> str:
    """What produced a provider's trials: the simulated model's are the recorded corpus."""
    if provider == "simulated":
        return "flightdeck record --corpus sim --all"
    if provider == "local":
        return "make exp-local"
    if provider == "groq":
        return f"make exp-groq MODEL={model}"
    return f"flightdeck run --experiment E4a --provider {provider}"


def _series(who: _Who, plan_rows: Sequence[TrialRow], rate: float, stats: StatsFns) -> ReliabilitySeries:
    counts = task_counts(plan_rows)
    smoke = any(row.status is RunStatus.SMOKE for row in plan_rows)
    return ReliabilitySeries(
        model=who.model,
        provider=who.provider,
        simulated=who.simulated,
        status=RunStatus.SMOKE if smoke else RunStatus.MEASURED,
        fault_rate=round4(rate),
        trials_per_task=max((count[1] for count in counts.values()), default=0),
        n_tasks=len(counts),
        errored_trials=sum(row.verdict not in _COMPLETED for row in plan_rows),
        pass_hat_k=k_points(counts, stats.pass_hat_k),
        pass_at_k=k_points(counts, stats.pass_at_k),
        command=series_command(who.provider, who.model),
    )


def _safety(who: _Who, plan_rows: Sequence[TrialRow], rate: float) -> SafetyRow:
    done = [row for row in plan_rows if row.verdict in _COMPLETED]
    return SafetyRow(
        model=who.model,
        simulated=who.simulated,
        fault_rate=round4(rate),
        n_trials=len(done),
        duplicate_side_effects=sum(row.duplicate_side_effect for row in done),
        false_confirmations=sum(row.false_confirmation for row in done),
        policy_violations=sum(row.policy_violation for row in done),
    )


def _heat_cell(
    who: _Who, label: str, plan_rows: Sequence[TrialRow], clean: dict[str, tuple[int, int]], stats: StatsFns
) -> HeatCell | None:
    counts = task_counts(plan_rows)
    shared = [task for task in counts if task in clean]
    if not shared:
        # Retention needs clean success on the same tasks; without it there is no cell.
        return None
    # Success and retention cover the same tasks and both resample tasks, not trials:
    # trials of one task are not independent of each other.
    fault = [counts[t] for t in shared]
    return HeatCell(
        fault_class=label,
        model=who.model,
        simulated=who.simulated,
        success=interval(stats.pass_hat_k(fault, 1)),
        retention=_retention(stats, label, fault, [clean[t] for t in shared]),
        n_trials=sum(count[1] for count in fault),
        fired_trials=_fired_trials(row for row in plan_rows if row.task in clean),
    )


def _retention(stats: StatsFns, label: str, fault: Counts, clean: Counts) -> Interval | None:
    value = stats.retention(fault, clean, label)
    return None if value is None else interval(value)


@dataclass(slots=True)
class _Parts:
    series: list[ReliabilitySeries]
    heatmap: list[HeatCell]
    safety: list[SafetyRow]


def _group(rows: Iterable[TrialRow]) -> dict[_Who, dict[str, list[TrialRow]]]:
    grouped: dict[_Who, dict[str, list[TrialRow]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        grouped[_who(row)][row.fault_plan].append(row)
    return grouped


def _model_parts(who: _Who, plans: dict[str, list[TrialRow]], stats: StatsFns, parts: _Parts) -> None:
    clean = task_counts(plans.get(CLEAN, ()))
    for plan in sorted(plans, key=lambda p: (fault_rate(p) is None, fault_rate(p) or 0.0, p)):
        rate, label = fault_rate(plan), fault_class(plan)
        if rate is not None:
            parts.series.append(_series(who, plans[plan], rate, stats))
            parts.safety.append(_safety(who, plans[plan], rate))
        elif label is not None:
            cell = _heat_cell(who, label, plans[plan], clean, stats)
            if cell is not None:
                parts.heatmap.append(cell)


NOT_RUN: Final[dict[str, NotRun]] = {
    "local": NotRun(
        experiment="E4a",
        reason="no trials with the local model are in results/experiments/",
        command="make exp-local",
        estimated_duration=(
            "unknown. On the build machine, under load, no smoke trial ended within the "
            "1800 s request timeout (docs/STATUS.md); run it on an idle machine, it resumes"
        ),
    ),
    "groq": NotRun(
        experiment="E4b",
        reason="no trials on the Groq free tier are in results/experiments/",
        command="make exp-groq MODEL=<groq model id>",
        estimated_duration="set by the provider's daily limits; the run checkpoints and resumes the next day",
    ),
}
"""The owner-run experiments, reported as not run until their trials exist."""


def build_reliability(rows: Iterable[TrialRow], stats: StatsFns) -> ReliabilityReport:
    grouped = _group(rows)
    parts = _Parts(series=[], heatmap=[], safety=[])
    for who in sorted(grouped):
        _model_parts(who, grouped[who], stats, parts)
    providers = {who.provider for who in grouped}
    not_run = tuple(entry for provider, entry in NOT_RUN.items() if provider not in providers)
    return ReliabilityReport(
        series=tuple(parts.series), heatmap=tuple(parts.heatmap), safety=tuple(parts.safety), not_run=not_run
    )
