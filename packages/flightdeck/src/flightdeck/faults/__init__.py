"""Fault plans: loading, the seeded schedule, and every operator on both channels.

What the rest of Flightdeck uses:

- load_plan(path) -> LoadedPlan(plan, plan_hash)
- SeededSchedule(plan, plan_hash, seed=, subject=, task=, trial=): a FaultScheduleFactory
- FaultStage(schedule, clock, channel, eligible): the Interceptor for the ``faults`` slot
- ToolFaultRenderer(clock), ModelFaultRenderer(clock): FaultRenderers for Fail decisions
"""

from flightdeck.faults.plan import MAX_PLAN_BYTES, LoadedPlan, load_plan, parse_plan
from flightdeck.faults.render import ModelFaultRenderer, ToolFaultRenderer
from flightdeck.faults.schedule import RuleSchedule, SeededSchedule
from flightdeck.faults.stage import FaultStage

__all__ = [
    "MAX_PLAN_BYTES",
    "FaultStage",
    "LoadedPlan",
    "ModelFaultRenderer",
    "RuleSchedule",
    "SeededSchedule",
    "ToolFaultRenderer",
    "load_plan",
    "parse_plan",
]
