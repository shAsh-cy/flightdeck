"""What makes repeated trials with a real model separate samples (docs/ADR/0021-trial-sampling.md).

The agents send temperature 0 and seed 0 on every request and never learn which trial
they are in, so without this every trial of a task would ask the model the same thing
the same way. The sampling settings are put into the request on its way to the provider,
after it was keyed and recorded, so the agent and its cassette are unaffected. The
simulated model draws from the trial's own coordinates and does not come through here.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Final, Self

import msgspec

from flightdeck.canonical.seeds import choice_index, uniform
from flightdeck.contracts.config import ProviderConfig
from flightdeck.contracts.errors import ConfigError, ProviderError
from flightdeck.contracts.ports import Provider
from flightdeck.providers.http import decode_object
from flightdeck_core.types import Context, Frame

__all__ = ["DEFAULT_TEMPERATURE", "Sampling", "TrialProvider", "sampling_temperature", "trial_seed"]

DEFAULT_TEMPERATURE: Final = 0.7
SEED_RANGE: Final = 2**31
"""Seeds are drawn from [0, 2**31): servers that store them in 32 bits accept every one."""
PROVIDER_SHARE: Final = 0.9
"""Of the trial's wall-clock bound, what its provider calls may take."""

_ENCODER: Final = msgspec.json.Encoder()


def sampling_temperature(config: ProviderConfig) -> float:
    """``extra_body.temperature`` when the provider sets one, else the default."""
    value = config.extra_body.get("temperature", DEFAULT_TEMPERATURE)
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        raise ConfigError(f"extra_body.temperature must be a number of at least 0, not {value!r}")
    return float(value)


def trial_seed(run_seed: int, trial: int) -> int:
    """The model seed of a trial. The same for the baseline and the candidate of a pair,
    and for every task and fault plan, so a pair differs in the agent only."""
    return choice_index(uniform(run_seed, "model-seed", trial), SEED_RANGE)


@dataclass(frozen=True, slots=True, kw_only=True)
class Sampling:
    temperature: float
    seed: int

    @classmethod
    def for_trial(cls, config: ProviderConfig, *, run_seed: int, trial: int) -> Self:
        if "seed" in config.extra_body:
            raise ConfigError(
                "extra_body.seed would give every trial the same model seed; remove it "
                "(each trial's seed is derived from the run seed and the trial index)"
            )
        return cls(temperature=sampling_temperature(config), seed=trial_seed(run_seed, trial))

    def apply(self, body: bytes) -> bytes:
        """``body`` with these settings; one that is not a JSON object is left to the
        provider to refuse."""
        payload = decode_object(body)
        if payload is None:
            return body
        return _ENCODER.encode({**payload, "temperature": self.temperature, "seed": self.seed})


class TrialProvider:
    """A shared provider as one trial sees it: the trial's sampling settings, and a bound
    on the time its calls may take.

    The bound ends a trial whose time went into the provider as a provider failure,
    which is ``errored`` (I5), before the trial's own timeout would call the agent slow.
    """

    __slots__ = ("_allowance_s", "_inner", "_sampling", "_spent_s")

    def __init__(self, inner: Provider, sampling: Sampling, trial_timeout_s: float) -> None:
        self._inner = inner
        self._sampling = sampling
        self._allowance_s = trial_timeout_s * PROVIDER_SHARE
        self._spent_s = 0.0

    @property
    def name(self) -> str:
        return self._inner.name

    async def complete(self, ctx: Context, request: Frame) -> Frame:
        sampled = msgspec.structs.replace(request, body=self._sampling.apply(request.body))
        clock = asyncio.get_running_loop()
        start = clock.time()
        try:
            async with asyncio.timeout(max(0.0, self._allowance_s - self._spent_s)) as bound:
                return await self._inner.complete(ctx, sampled)
        except TimeoutError as exc:
            if not bound.expired():
                raise
            raise ProviderError(
                f"{self.name}: the trial's model calls took more than {self._allowance_s:g} s, "
                f"{PROVIDER_SHARE:.0%} of its time limit"
            ) from exc
        finally:
            self._spent_s += clock.time() - start

    async def aclose(self) -> None:
        """Nothing to release: the shared provider outlives the trial."""
