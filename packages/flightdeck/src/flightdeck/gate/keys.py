"""Paired trial keys and the order the sequential strategies visit them in."""

from __future__ import annotations

from collections.abc import Sequence

from flightdeck.contracts.ports import TrialKey


def gate_keys(
    tasks: Sequence[str], fault_plans: Sequence[str], *, seed: int, trials: int
) -> tuple[TrialKey, ...]:
    """Every key of a gate run (tasks x fault plans x trial 0..trials-1), in round-robin order."""
    return tuple(
        TrialKey(task=task, fault_plan=plan, seed=seed, trial=trial)
        for trial in range(trials)
        for plan in fault_plans
        for task in tasks
    )


def round_robin(keys: Sequence[TrialKey]) -> tuple[TrialKey, ...]:
    """Trial index outermost, then fault plan, then task.

    A sequential test that stops early has then seen every task and plan about
    equally often, so an early decision is not driven by the first few tasks.
    Plans and tasks keep the order of their first appearance in ``keys``.
    """
    plan_rank = {plan: i for i, plan in enumerate(dict.fromkeys(k.fault_plan for k in keys))}
    task_rank = {task: i for i, task in enumerate(dict.fromkeys(k.task for k in keys))}
    return tuple(sorted(keys, key=lambda k: (k.trial, plan_rank[k.fault_plan], task_rank[k.task], k.seed)))
