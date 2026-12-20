"""Which trials a command runs: the E1 corpus, the E4 experiments, single cells.

Definitions follow docs/EXPERIMENTS.md and are not changed after results exist.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

import msgspec

from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.errors import ConfigError
from flightdeck.contracts.faultplan import ModelOperator, ToolOperator
from flightdeck.contracts.ports import CassetteRef, TaskLike, TrialKey
from flightdeck.runner.spec import TrialSpec

MASTER_SEED: Final = 20261219
GATE_PLANS: Final = ("clean", "mixed-30")
GATE_TRIALS: Final = 8


def single_class_plans() -> tuple[str, ...]:
    """The 15 single-class plans: ``tool-<operator>-30`` and ``model-<operator>-30``."""
    tools = tuple(f"tool-{op.value}-30" for op in ToolOperator)
    return tools + tuple(f"model-{op.value}-30" for op in ModelOperator)


def grid(
    task_ids: Iterable[str], plans: Sequence[str], trials: int, seed: int = MASTER_SEED
) -> list[TrialKey]:
    """Every (task, plan, trial) in task, plan, trial order."""
    return [
        TrialKey(task=task, fault_plan=plan, seed=seed, trial=trial)
        for task in task_ids
        for plan in plans
        for trial in range(trials)
    ]


def e1_corpus(task_ids: Sequence[str]) -> list[TrialKey]:
    """Gate corpus (tasks x {clean, mixed-30} x trials 0 to 7) then the coverage corpus
    (tasks x 15 single-class plans x trial 0): 744 trajectories for 24 tasks."""
    return grid(task_ids, GATE_PLANS, GATE_TRIALS) + grid(task_ids, single_class_plans(), 1)


class ExperimentDef(msgspec.Struct, frozen=True, kw_only=True):
    id: str
    plans: tuple[str, ...]
    trials: int
    first_per_subject: int | None = None
    """Use only the first n tasks of each subject (by id); None for every task."""

    def keys(self, tasks: Sequence[TaskLike]) -> list[TrialKey]:
        chosen = sorted(task.id for task in tasks)
        if self.first_per_subject is not None:
            per_subject: dict[str, list[str]] = {}
            for task in sorted(tasks, key=lambda t: t.id):
                per_subject.setdefault(task.subject, []).append(task.id)
            chosen = sorted(i for ids in per_subject.values() for i in ids[: self.first_per_subject])
        return grid(chosen, self.plans, self.trials)


EXPERIMENTS: Final[Mapping[str, ExperimentDef]] = {
    "E4a": ExperimentDef(id="E4a", plans=("clean", "mixed-10", "mixed-30"), trials=8),
    "E4b": ExperimentDef(id="E4b", plans=("clean", "mixed-30"), trials=8, first_per_subject=4),
}


def experiment(experiment_id: str) -> ExperimentDef:
    try:
        return EXPERIMENTS[experiment_id]
    except KeyError:
        raise ConfigError(f"unknown experiment {experiment_id!r}; known: {', '.join(EXPERIMENTS)}") from None


@dataclass(frozen=True, slots=True, kw_only=True)
class SpecFactory:
    """Turns trial keys into specs for one agent, provider and corpus."""

    tasks: Mapping[str, TaskLike]
    corpus: str
    agent: str
    agent_id: str
    provider: str
    model: str
    simulated: bool
    provider_id: str = ""
    """See TrialSpec.provider_id."""
    branch: str = ""
    """See TrialSpec.branch."""

    def for_agent(self, agent: str, agent_id: str) -> SpecFactory:
        return dataclasses.replace(self, agent=agent, agent_id=agent_id)

    @property
    def recorded_provider(self) -> str:
        """What a manifest recorded with this factory's provider settings says."""
        return self.provider_id or self.provider

    def in_corpus(self, corpus: str) -> SpecFactory:
        return dataclasses.replace(self, corpus=corpus)

    def with_branch(self, corpus: str) -> SpecFactory:
        """Write the agent's live trajectories to ``corpus`` instead of the default branch."""
        return dataclasses.replace(self, branch=corpus)

    def task(self, task_id: str) -> TaskLike:
        try:
            return self.tasks[task_id]
        except KeyError:
            raise ConfigError(f"the suite has no task {task_id!r}") from None

    def ref(self, key: TrialKey) -> CassetteRef:
        task = self.task(key.task)
        return CassetteRef(
            corpus=self.corpus,
            subject=task.subject,
            task=key.task,
            fault_plan=key.fault_plan,
            seed=key.seed,
            trial=key.trial,
        )

    def spec(self, run_id: str, key: TrialKey, mode: Mode) -> TrialSpec:
        task = self.task(key.task)
        return TrialSpec(
            run_id=run_id,
            corpus=self.corpus,
            agent=self.agent,
            agent_id=self.agent_id,
            provider=self.provider,
            provider_id=self.provider_id or self.provider,
            model=self.model,
            simulated=self.simulated,
            subject=task.subject,
            task=key.task,
            era=task.era,
            fault_plan=key.fault_plan,
            seed=key.seed,
            trial=key.trial,
            mode=mode,
            branch=self.branch,
        )


def key_of(ref: CassetteRef) -> TrialKey:
    return TrialKey(task=ref.task, fault_plan=ref.fault_plan, seed=ref.seed, trial=ref.trial)


__all__ = [
    "EXPERIMENTS",
    "GATE_PLANS",
    "GATE_TRIALS",
    "MASTER_SEED",
    "ExperimentDef",
    "SpecFactory",
    "e1_corpus",
    "experiment",
    "grid",
    "key_of",
    "single_class_plans",
]
