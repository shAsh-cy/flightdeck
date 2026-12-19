"""Root of the typed exception hierarchy for the flightdeck package.

Every module raises a subclass of FlightdeckError. Only process boundaries
(cli/main.py, the gateway's ASGI app, the runner's trial supervisor) catch
broader exceptions, log them with context and turn them into an exit code or
an ``errored`` trial.
"""

from __future__ import annotations


class FlightdeckError(Exception):
    """Base class for every error Flightdeck raises on purpose."""


class ConfigError(FlightdeckError):
    """flightdeck.toml, a fault plan or a CLI argument is invalid."""


class InputLimitError(FlightdeckError):
    """An input file exceeded a size, depth or path limit."""


class CassetteError(FlightdeckError):
    """A cassette is missing, malformed or fails its hash chain."""


class ReplayDivergenceError(FlightdeckError):
    """Strict replay received a request with no recorded match.

    Carries the structured diff so the trial can end with verdict ``diverged``.
    """

    def __init__(self, step_index: int, diff: dict[str, object]) -> None:
        super().__init__(f"replay diverged at step {step_index}")
        self.step_index = step_index
        self.diff = diff


class QuotaExhaustedError(FlightdeckError):
    """A provider limit was reached; the run checkpoints and exits resumable."""


class InfrastructureError(FlightdeckError):
    """A failure Flightdeck did not inject: a real 429, a crashed tool server.

    Trials that raise it are marked ``errored`` and excluded from statistics (I5).
    """


class ProviderError(InfrastructureError):
    """An upstream model provider failed in a way that is not an injected fault."""


class ToolServerError(InfrastructureError):
    """A tool server process crashed or broke the protocol."""
