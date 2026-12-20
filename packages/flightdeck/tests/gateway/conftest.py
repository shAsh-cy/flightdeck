"""Fakes for the session and registry the gateway talks to, and an in-process client."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import httpx
import pytest

from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.errors import InfrastructureError
from flightdeck.contracts.ports import StepTicket
from flightdeck.gateway import HubInfo, create_gateway_app
from flightdeck.providers.http import response_frame
from flightdeck_core.types import Channel, Era, Frame

INFO = HubInfo(
    run_id="run-1",
    mode=Mode.RECORD,
    cassette_dir="/tmp/corpus/refunds/refunds-01/clean/s1-t0",
    spool_path="/tmp/spool.jsonl",
    fault_plan_path=None,
    plan_hash="ph",
    seed=1,
    subject="refunds",
    task="refunds-01",
    trial=0,
    eligible=("issue_refund", "lookup_order"),
    model="simulated-v1",
)


class FakeCoordinator:
    def __init__(self) -> None:
        self.calls: list[tuple[Channel, str]] = []

    async def begin(self, channel: Channel, key: str) -> StepTicket:
        self.calls.append((channel, key))
        step = len(self.calls) - 1
        return StepTicket(step=step, occurrence=0, vt_ms=step * 1000)


@dataclass
class FakeSession:
    response: Frame | BaseException | None = field(
        default_factory=lambda: response_frame(200, b'{"ok":true}')
    )
    exchanges: list[tuple[Channel, Era, Frame]] = field(default_factory=list)
    fake_coordinator: FakeCoordinator = field(default_factory=FakeCoordinator)

    @property
    def coordinator(self) -> FakeCoordinator:
        return self.fake_coordinator

    async def exchange(self, channel: Channel, era: Era, request: Frame) -> Frame | None:
        self.exchanges.append((channel, era, request))
        if isinstance(self.response, BaseException):
            raise self.response
        return self.response


@dataclass
class FakeRegistry:
    sessions: dict[str, FakeSession] = field(default_factory=dict)
    infos: dict[str, HubInfo] = field(default_factory=dict)
    reported: list[tuple[str, InfrastructureError]] = field(default_factory=list)

    def get(self, token: str) -> FakeSession | None:
        return self.sessions.get(token)

    def info(self, token: str) -> HubInfo | None:
        return self.infos.get(token)

    def report_infrastructure_error(self, token: str, error: InfrastructureError) -> None:
        self.reported.append((token, error))


@pytest.fixture
def session() -> FakeSession:
    return FakeSession()


@pytest.fixture
def registry(session: FakeSession) -> FakeRegistry:
    return FakeRegistry(sessions={"tok": session}, infos={"tok": INFO})


@pytest.fixture
async def client(registry: FakeRegistry) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_gateway_app(registry))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as http:
        yield http


@pytest.fixture
def info() -> HubInfo:
    return INFO
