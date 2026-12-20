"""Fault plans: loading, the seeded schedule, and every operator on both channels.

What the rest of Flightdeck uses:

- load_plan(path) -> LoadedPlan(plan, plan_hash)
- SeededSchedule(plan, plan_hash, seed=, subject=, task=, trial=): a FaultScheduleFactory
- FaultStage(schedule, clock, channel, eligible): the Interceptor for the ``faults`` slot;
  FaultStage.observe_served(ServedExchange) accounts for a request replay answered
- ToolFaultRenderer(clock), ModelFaultRenderer(clock): FaultRenderers for Fail decisions
- elapsed_ms(fault): the virtual time a recorded fault took, for strict replay
"""

from flightdeck.faults.plan import MAX_PLAN_BYTES, LoadedPlan, load_plan, parse_plan
from flightdeck.faults.render import ModelFaultRenderer, ToolFaultRenderer
from flightdeck.faults.schedule import RuleSchedule, SeededSchedule
from flightdeck.faults.stage import FaultStage, ServedExchange
from flightdeck.faults.timing import elapsed_ms

__all__ = [
    "MAX_PLAN_BYTES",
    "FaultStage",
    "LoadedPlan",
    "ModelFaultRenderer",
    "RuleSchedule",
    "SeededSchedule",
    "ServedExchange",
    "ToolFaultRenderer",
    "elapsed_ms",
    "load_plan",
    "parse_plan",
]
