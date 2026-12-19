"""Paired Bernoulli outcomes with given margins and correlation.

Let B ~ Bernoulli(pb) be the baseline outcome and C ~ Bernoulli(pc) the
candidate's, with Pearson correlation rho. For two Bernoulli variables
    Cov(B, C) = P(B=1, C=1) - pb pc  and  Var = p (1 - p),
so the joint distribution is fixed by the margins and rho:
    p11 = pb pc + rho sqrt(pb (1 - pb) pc (1 - pc))
    p10 = pb - p11   (regression: baseline passed, candidate failed)
    p01 = pc - p11   (improvement)
    p00 = 1 - pb - pc + p11
All four must be probabilities, so rho is feasible only when
    max(0, pb + pc - 1) <= p11 <= min(pb, pc)
(the Frechet bounds). A pair is then drawn from one uniform u by cutting [0, 1)
into the cells, which reproduces the joint exactly.

Note that p10 - p01 = pb - pc for every rho: correlation moves the same mass out
of both discordant cells, so it changes how many pairs are discordant but not
the expected drift in success rate.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from flightdeck.stats.errors import StatsError

_TOLERANCE = 1e-12


class InfeasibleCorrelationError(StatsError):
    """No joint distribution has these margins and this correlation."""


@dataclass(frozen=True, slots=True)
class PairProbabilities:
    regression: float
    """p10: baseline passed, candidate failed."""
    improvement: float
    """p01: baseline failed, candidate passed."""

    @property
    def discordance(self) -> float:
        return self.regression + self.improvement


def pair_probabilities(p_baseline: float, p_candidate: float, rho: float) -> PairProbabilities:
    for name, value in (("p_baseline", p_baseline), ("p_candidate", p_candidate)):
        if not 0.0 <= value <= 1.0:
            raise StatsError(f"{name} must be in [0, 1], got {value}")
    if not -1.0 <= rho <= 1.0:
        raise StatsError(f"rho must be in [-1, 1], got {rho}")
    spread = math.sqrt(p_baseline * (1 - p_baseline) * p_candidate * (1 - p_candidate))
    both = p_baseline * p_candidate + rho * spread
    low, high = max(0.0, p_baseline + p_candidate - 1.0), min(p_baseline, p_candidate)
    if both < low - _TOLERANCE or both > high + _TOLERANCE:
        raise InfeasibleCorrelationError(
            f"rho={rho} is infeasible for margins {p_baseline}, {p_candidate}: "
            f"p11={both:.6f} outside [{low:.6f}, {high:.6f}]"
        )
    both = min(max(both, low), high)
    return PairProbabilities(regression=p_baseline - both, improvement=p_candidate - both)
