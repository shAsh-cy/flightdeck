"""Gate parameters, validated once when a strategy is configured."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.config import GateConfig
from flightdeck.gate.errors import ForbiddenModeError
from flightdeck.stats.gatetest import GateTest

GATE_MODES: Final = frozenset({Mode.REPLAY, Mode.REPLAY_THEN_LIVE})
"""Explore mode serves nearest-neighbour matches for changed requests, which would
mask exactly the regressions the gate exists to find (docs/DESIGN.md section 8).
Record mode has no baseline to compare against."""


@dataclass(frozen=True, slots=True)
class GateSettings:
    mode: Mode
    alpha: float = 0.05
    beta: float = 0.20
    min_effect: float = 0.20
    budget_trials: int = 400
    fixed_n: int = 8
    seed: int = 20261219
    """Gate seed (GateConfig.seed); keys the sampling order."""
    simulated: bool = False
    """Results come from the simulated model; carried into GateResult for labelling."""

    def __post_init__(self) -> None:
        if self.mode not in GATE_MODES:
            allowed = ", ".join(sorted(GATE_MODES))
            raise ForbiddenModeError(f"the gate refuses cassette mode {self.mode!s}; allowed: {allowed}")

    @classmethod
    def from_config(cls, config: GateConfig, *, mode: Mode, simulated: bool = False) -> GateSettings:
        return cls(
            mode=mode,
            alpha=config.alpha,
            beta=config.beta,
            min_effect=config.min_effect,
            budget_trials=config.budget_trials,
            fixed_n=config.fixed_n,
            seed=config.seed,
            simulated=simulated,
        )

    def test(self) -> GateTest:
        """Both sequential tests. GateConfig.reference_success is not used: the
        discordant-pair SPRT is sized at the worst-case baseline rate, so it holds
        its error rates whatever the suite's success rate (docs/ADR/0012)."""
        return GateTest.from_effect(alpha=self.alpha, beta=self.beta, min_effect=self.min_effect)
