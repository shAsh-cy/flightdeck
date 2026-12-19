"""How much virtual time an injected fault takes.

The operators advance the trial clock by this amount when they fire. Strict replay
serves the recorded response without running the operator, so the runner advances
the clock by the same amount for each fault recorded on a replayed step; otherwise
an unchanged agent would reach its next request earlier than it did when recorded.
"""

from __future__ import annotations

from typing import Final

from flightdeck.canonical.seeds import uniform
from flightdeck.contracts.faultplan import ModelOperator, ToolOperator
from flightdeck.faults.params import int_param
from flightdeck_core.types import Channel, InjectedFault

__all__ = ["elapsed_ms"]

_WAITS_FOR_TIMEOUT: Final = frozenset(
    {
        (Channel.TOOL, ToolOperator.TIMEOUT_BEFORE_COMMIT.value),
        (Channel.TOOL, ToolOperator.TIMEOUT_AFTER_COMMIT.value),
        (Channel.MODEL, ModelOperator.TIMEOUT.value),
    }
)


def elapsed_ms(fault: InjectedFault) -> int:
    """Virtual milliseconds the fault adds to the exchange it fired on; 0 for most."""
    if (fault.channel, fault.operator) in _WAITS_FOR_TIMEOUT:
        # The agent waited for the whole timeout before giving up, whichever side of
        # the commit the fault sits on.
        return int_param(fault, "timeout_ms")
    if (fault.channel, fault.operator) == (Channel.TOOL, ToolOperator.LATENCY.value):
        low, high = int_param(fault, "min_ms"), int_param(fault, "max_ms")
        # fault.draw is itself a function of the full coordinates, so it stands in for
        # plan hash, seed, subject, task and trial here.
        u = uniform(fault.draw, fault.channel.value, fault.target, fault.ordinal, fault.attempt, "latency")
        return low + min(int(u * (high - low + 1)), high - low)
    return 0
