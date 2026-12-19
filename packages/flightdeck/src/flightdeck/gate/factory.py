"""Building a strategy by name."""

from __future__ import annotations

from flightdeck.contracts.ports import GateStrategy
from flightdeck.contracts.results import Strategy
from flightdeck.gate.fixed import FixedN
from flightdeck.gate.impact import SequentialImpact
from flightdeck.gate.masking import MaskingAudit
from flightdeck.gate.sequential import Sequential
from flightdeck.gate.settings import GateSettings


def build_strategy(
    strategy: Strategy, settings: GateSettings, masking: MaskingAudit | None = None
) -> GateStrategy:
    if strategy is Strategy.FIXED_N:
        return FixedN(settings)
    if strategy is Strategy.SEQUENTIAL:
        return Sequential(settings)
    return SequentialImpact(settings, masking)
