"""The 24 tasks: ``TASKS`` by id, with their seeds and checker expectations."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from flightdeck_subjects.contracts import TaskSpec
from flightdeck_subjects.errors import UnknownTaskError
from flightdeck_subjects.tasks import calendar, catalog, refunds
from flightdeck_subjects.tasks.spec import Expectation, SeedData

TASKS: Final[Mapping[str, TaskSpec]] = MappingProxyType(
    {task.id: task for module in (refunds, catalog, calendar) for task in module.TASKS}
)

EXPECTATIONS: Final[Mapping[str, Expectation]] = MappingProxyType(
    {**refunds.EXPECTED, **catalog.EXPECTED, **calendar.EXPECTED}
)

SEEDS: Final[Mapping[str, SeedData]] = MappingProxyType(
    {"refunds": refunds.SEED, "catalog": catalog.SEED, "calendar": calendar.SEED}
)


def get_task(task_id: str) -> TaskSpec:
    try:
        return TASKS[task_id]
    except KeyError:
        raise UnknownTaskError(task_id) from None


__all__ = ["EXPECTATIONS", "SEEDS", "TASKS", "get_task"]
