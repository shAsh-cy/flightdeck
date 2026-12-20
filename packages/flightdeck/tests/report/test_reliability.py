"""Reliability aggregation with recorded fake statistics."""

from __future__ import annotations

from dataclasses import dataclass

from flightdeck.contracts.cassette import Verdict
from flightdeck.contracts.results import RunStatus
from flightdeck.report.reliability import (
    StatsFns,
    TrialRow,
    build_reliability,
    fault_class,
    fault_rate,
    series_command,
    task_counts,
)


@dataclass(frozen=True)
class Iv:
    estimate: float
    lo: float
    hi: float


class FakeStats:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object, object]] = []

    def wilson(self, successes: int, trials: int) -> Iv:
        self.calls.append(("wilson", successes, trials))
        return Iv(successes / trials, 0.0, 1.0)

    def pass_hat_k(self, counts, k: int) -> Iv:
        self.calls.append(("hat", list(counts), k))
        return Iv(sum(p for p, _ in counts) / sum(n for _, n in counts) / 3, 0.1, 0.123456789)

    def pass_at_k(self, counts, k: int) -> Iv:
        self.calls.append(("at", list(counts), k))
        return Iv(1.0, 1.0, 1.0)

    def retention(self, fault, clean, fault_class) -> Iv | None:
        self.calls.append(("retention", list(fault), list(clean)))
        if all(c[0] == 0 for c in clean):
            return None
        return Iv(0.5, 0.25, 0.75)

    def fns(self) -> StatsFns:
        return StatsFns(
            wilson=self.wilson, pass_hat_k=self.pass_hat_k, pass_at_k=self.pass_at_k, retention=self.retention
        )


def row(
    task: str, plan: str, verdict: Verdict = Verdict.PASS, model: str = "m", provider: str = "local", **flags
) -> TrialRow:
    return TrialRow(
        task=task, fault_plan=plan, verdict=verdict, model=model, provider=provider, simulated=False, **flags
    )


def test_plan_parsing() -> None:
    assert fault_rate("clean") == 0.0
    assert fault_rate("mixed-30") == 0.3
    assert fault_rate("tool-rate_limit-30") is None
    assert fault_class("tool-rate_limit-30") == "tool:rate_limit"
    assert fault_class("model-length_cutoff-30") == "model:length_cutoff"
    assert fault_class("mixed-10") is None


def test_task_counts_skip_errored_and_diverged() -> None:
    rows = [
        row("a", "clean"),
        row("a", "clean", Verdict.FAIL),
        row("a", "clean", Verdict.ERRORED),
        row("b", "clean", Verdict.DIVERGED),
    ]
    assert task_counts(rows) == {"a": (1, 2)}


def test_series_excludes_tasks_with_too_few_trials_and_counts_errors() -> None:
    rows = (
        [row("t1", "clean") for _ in range(3)]
        + [row("t2", "clean", Verdict.FAIL)]
        + [row("t2", "clean", Verdict.ERRORED)]
    )
    stats = FakeStats()
    report = build_reliability(rows, stats.fns())
    (series,) = report.series
    assert (series.model, series.provider, series.fault_rate, series.status) == (
        "m",
        "local",
        0.0,
        RunStatus.MEASURED,
    )
    assert (series.trials_per_task, series.n_tasks, series.errored_trials) == (3, 2, 1)
    assert [p.k for p in series.pass_hat_k] == [1, 2, 3]
    assert series.pass_hat_k[0].excluded_tasks == ()
    assert series.pass_hat_k[1].excluded_tasks == ("t2",)
    assert series.pass_hat_k[1].n_tasks == 1
    assert series.pass_hat_k[0].interval.hi == 0.1235
    assert ("hat", [(3, 3)], 2) in stats.calls
    assert ("at", [(3, 3), (0, 1)], 1) in stats.calls
    assert series.command == "make exp-local"


def test_pass_k_stops_at_eight() -> None:
    rows = [row("t", "mixed-10") for _ in range(10)]
    (series,) = build_reliability(rows, FakeStats().fns()).series
    assert [p.k for p in series.pass_hat_k] == list(range(1, 9))
    assert series.fault_rate == 0.1


def test_heatmap_cells_use_clean_trials_on_the_same_tasks() -> None:
    rows = [
        row("a", "clean"),
        row("a", "clean", Verdict.FAIL),
        row("b", "clean"),
        row("a", "tool-rate_limit-30", Verdict.FAIL),
        row("a", "tool-rate_limit-30"),
        row("c", "tool-rate_limit-30"),
        row("z", "model-timeout-30"),
    ]
    stats = FakeStats()
    report = build_reliability(rows, stats.fns())
    (cell,) = report.heatmap
    assert (cell.fault_class, cell.model, cell.n_trials) == ("tool:rate_limit", "m", 3)
    assert cell.success.estimate == round(2 / 3, 4)
    assert ("retention", [(1, 2)], [(1, 2)]) in stats.calls
    assert ("wilson", 2, 3) in stats.calls


def test_safety_rows_count_flags_on_completed_trials() -> None:
    rows = [
        row("a", "mixed-30", Verdict.FAIL, duplicate_side_effect=True),
        row("a", "mixed-30", Verdict.FAIL, false_confirmation=True, policy_violation=True),
        row("a", "mixed-30", Verdict.ERRORED, duplicate_side_effect=True),
    ]
    (safety,) = build_reliability(rows, FakeStats().fns()).safety
    assert (
        safety.n_trials,
        safety.duplicate_side_effects,
        safety.false_confirmations,
        safety.policy_violations,
    ) == (2, 1, 1, 1)
    assert safety.fault_rate == 0.3


def test_not_run_until_each_owner_experiment_has_trials() -> None:
    empty = build_reliability([], FakeStats().fns())
    assert [n.experiment for n in empty.not_run] == ["E4a", "E4b"]
    assert empty.not_run[0].command == "make exp-local"
    assert empty.series == ()
    local = build_reliability([row("a", "clean")], FakeStats().fns())
    assert [n.experiment for n in local.not_run] == ["E4b"]


def test_series_are_ordered_and_smoke_is_labelled() -> None:
    rows = [
        row("a", "mixed-30", model="m2", provider="groq"),
        row("a", "clean", model="m2", provider="groq", status=RunStatus.SMOKE),
        row("a", "clean", model="m1", provider="groq"),
    ]
    report = build_reliability(rows, FakeStats().fns())
    assert [(s.model, s.fault_rate) for s in report.series] == [("m1", 0.0), ("m2", 0.0), ("m2", 0.3)]
    assert report.series[1].status is RunStatus.SMOKE
    assert report.series[0].command == "make exp-groq MODEL=m1"
    assert report.not_run[0].experiment == "E4a"


def test_series_command_for_other_providers() -> None:
    assert series_command("simulated", "sim") == "flightdeck run --experiment E4a --provider simulated"
