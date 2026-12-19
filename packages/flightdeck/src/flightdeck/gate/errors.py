"""Typed errors of the gate."""

from __future__ import annotations

from flightdeck.contracts.errors import ConfigError, FlightdeckError


class GateError(FlightdeckError):
    """The gate could not reach a decision for a reason that is not the candidate's fault."""


class ForbiddenModeError(ConfigError):
    """The gate was configured with a cassette mode it must not use (for example explore)."""


class MutantsFileError(ConfigError):
    """mutants/mutants.toml or the mutants results file is invalid."""


class PatchError(GateError):
    """A change's patch does not apply to a copy of subjects/."""


class WorkerError(GateError):
    """A gate worker subprocess failed or printed something that is not a GateResult."""
