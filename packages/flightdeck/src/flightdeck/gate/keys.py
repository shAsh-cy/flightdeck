"""Paired trial keys and the order the sequential strategies visit them in."""

from __future__ import annotations

from collections.abc import Sequence

from flightdeck.canonical.seeds import choice_index, uniform
from flightdeck.contracts.ports import TrialKey


def gate_keys(
    tasks: Sequence[str], fault_plans: Sequence[str], *, seed: int, trials: int
) -> tuple[TrialKey, ...]:
    """Every key of a gate run: tasks x fault plans x trial 0..trials-1."""
    return tuple(
        TrialKey(task=task, fault_plan=plan, seed=seed, trial=trial)
        for trial in range(trials)
        for plan in fault_plans
        for task in tasks
    )


def strata(keys: Sequence[TrialKey]) -> frozenset[tuple[str, str]]:
    """The (task, fault plan) cells the keys cover."""
    return frozenset((k.task, k.fault_plan) for k in keys)


def sampling_order(keys: Sequence[TrialKey], *, seed: int) -> tuple[TrialKey, ...]:
    """Rounds by trial index; within a round, a seeded uniform permutation.

    The sequential tests treat the pairs they have seen as a random sample of the
    key population. A fixed order breaks that: visiting every task under the
    first fault plan first meant an early pass had seen no faulted trial at all.
    Round t holds every (task, fault plan) stratum once, with trial index t, and is
    shuffled by Fisher-Yates driven by uniform(seed, "gate-order", t, i), so every
    prefix of a round is a uniform random sample of strata without replacement.
    The order depends only on the seed and the set of keys, not on input order.
    """
    rounds: dict[int, list[TrialKey]] = {}
    for key in sorted(keys, key=lambda k: (k.trial, k.fault_plan, k.task, k.seed)):
        rounds.setdefault(key.trial, []).append(key)
    return tuple(key for t in sorted(rounds) for key in _shuffled(rounds[t], seed, t))


def _shuffled(items: list[TrialKey], seed: int, round_index: int) -> list[TrialKey]:
    out = list(items)
    for i in range(len(out) - 1, 0, -1):
        j = choice_index(uniform(seed, "gate-order", round_index, i), i + 1)
        out[i], out[j] = out[j], out[i]
    return out
