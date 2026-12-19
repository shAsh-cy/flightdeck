"""A real gateway app with a fake registry, reachable in process through httpx.ASGITransport."""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx
import pytest

from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.errors import InfrastructureError
from flightdeck.contracts.ports import StepTicket
from flightdeck.gateway import HubInfo, create_gateway_app
from flightdeck_core.types import Channel, Era, Frame

TOKEN = "trajectory-token"
GATEWAY_INFO = HubInfo(
    run_id="run-7",
    mode=Mode.REPLAY,
    cassette_dir="corpus/refunds/refunds-02/mixed-30/s3-t1",
    spool_path="spool/tool.jsonl",
    fault_plan_path="faultplans/mixed-30.toml",
    plan_hash="abc123",
    seed=3,
    subject="refunds",
    task="refunds-02",
    trial=1,
    eligible=("issue_refund",),
    model="simulated-v1",
)


class StepCounter:
    """The gateway-side coordinator: hands out steps in call order across channels."""

    def __init__(self) -> None:
        self.calls: list[tuple[Channel, str]] = []

    async def begin(self, channel: Channel, key: str) -> StepTicket:
        self.calls.append((channel, key))
        occurrence = sum(1 for _, seen in self.calls[:-1] if seen == key)
        return StepTicket(step=len(self.calls) - 1, occurrence=occurrence, vt_ms=0)


@dataclass
class Session:
    coordinator: StepCounter = field(default_factory=StepCounter)

    async def exchange(self, channel: Channel, era: Era, request: Frame) -> Frame | None:
        raise AssertionError("the proxy tests never send model requests")


@dataclass
class Registry:
    session: Session = field(default_factory=Session)

    def get(self, token: str) -> Session | None:
        return self.session if token == TOKEN else None

    def info(self, token: str) -> HubInfo | None:
        return GATEWAY_INFO if token == TOKEN else None

    def report_infrastructure_error(self, token: str, error: InfrastructureError) -> None:
        raise AssertionError("not expected in proxy tests")


@pytest.fixture
def registry() -> Registry:
    return Registry()


@pytest.fixture
def hub_transport(registry: Registry) -> httpx.ASGITransport:
    return httpx.ASGITransport(app=create_gateway_app(registry))
