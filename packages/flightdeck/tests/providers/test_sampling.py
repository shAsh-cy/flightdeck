"""Trials with a real model: a seed of their own, a temperature, a bound on provider time."""

from __future__ import annotations

import asyncio
import json

import pytest

from flightdeck.contracts.config import ProviderConfig
from flightdeck.contracts.errors import ConfigError, ProviderError
from flightdeck.providers import Sampling, TrialProvider
from flightdeck.providers.sampling import DEFAULT_TEMPERATURE, SEED_RANGE, trial_seed
from flightdeck_core.types import Channel, Context, Direction, Era, Frame, FrameKind

HOSTED = ProviderConfig(kind="openai", model="m")
BODY = b'{"model":"m","messages":[{"role":"user","content":"hi"}],"temperature":0.0,"seed":0}'
CONTEXT = Context(
    channel=Channel.MODEL,
    era=Era.OPENAI_CHAT,
    run_id="r",
    task_id="t",
    trial_index=0,
    step_index=0,
    virtual_time_ms=0,
)


def request(body: bytes = BODY) -> Frame:
    return Frame(channel=Channel.MODEL, direction=Direction.TO_UPSTREAM, kind=FrameKind.REQUEST, body=body)


class Upstream:
    name = "local"

    def __init__(self, delay_s: float = 0.0, error: Exception | None = None) -> None:
        self.delay_s = delay_s
        self.error = error
        self.bodies: list[bytes] = []

    async def complete(self, ctx: Context, request: Frame) -> Frame:
        del ctx
        self.bodies.append(request.body)
        await asyncio.sleep(self.delay_s)
        if self.error is not None:
            raise self.error
        return request

    async def aclose(self) -> None:
        raise AssertionError("a trial must not close the shared provider")


def trial(upstream: Upstream, index: int, timeout_s: float = 60.0) -> TrialProvider:
    return TrialProvider(upstream, Sampling.for_trial(HOSTED, run_seed=20261219, trial=index), timeout_s)


async def test_each_trial_asks_with_its_own_seed_and_repeats_it_exactly() -> None:
    upstream = Upstream()
    for index in (*range(8), 0):
        provider = trial(upstream, index)
        await provider.complete(CONTEXT, request())
        await provider.aclose()
        assert provider.name == "local"
    sent = [json.loads(body) for body in upstream.bodies]
    assert len({body["seed"] for body in sent}) == 8
    assert upstream.bodies[0] == upstream.bodies[-1]
    assert {body["temperature"] for body in sent} == {DEFAULT_TEMPERATURE}
    assert all(body["messages"] == json.loads(BODY)["messages"] for body in sent)


def test_the_seed_depends_on_the_run_seed_and_the_trial_only() -> None:
    seeds = {trial_seed(run, index) for run in (1, 2) for index in range(50)}
    assert len(seeds) == 100
    assert all(0 <= seed < SEED_RANGE for seed in seeds)


def test_the_temperature_is_configurable_and_the_seed_is_not() -> None:
    warm = ProviderConfig(kind="openai", model="m", extra_body={"temperature": 1})
    assert Sampling.for_trial(warm, run_seed=1, trial=0).temperature == 1.0
    for bad in ("hot", True, -0.1):
        config = ProviderConfig(kind="openai", model="m", extra_body={"temperature": bad})
        with pytest.raises(ConfigError, match="temperature must be a number"):
            Sampling.for_trial(config, run_seed=1, trial=0)
    seeded = ProviderConfig(kind="openai", model="m", extra_body={"seed": 7})
    with pytest.raises(ConfigError, match="same model seed"):
        Sampling.for_trial(seeded, run_seed=1, trial=0)


async def test_a_body_that_is_not_an_object_is_passed_on() -> None:
    upstream = Upstream()
    await trial(upstream, 0).complete(CONTEXT, request(b"[1]"))
    assert upstream.bodies == [b"[1]"]


async def test_time_spent_in_the_provider_ends_the_trial_as_a_provider_failure() -> None:
    provider = trial(Upstream(delay_s=0.06), 0, timeout_s=0.1)
    await provider.complete(CONTEXT, request())
    with pytest.raises(ProviderError, match="90% of its time limit"):
        await provider.complete(CONTEXT, request())


async def test_a_timeout_the_provider_raised_itself_is_not_relabelled() -> None:
    with pytest.raises(TimeoutError, match="inner"):
        await trial(Upstream(error=TimeoutError("inner")), 0).complete(CONTEXT, request())
