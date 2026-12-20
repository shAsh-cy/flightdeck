"""Process mode wired in one event loop: the gateway host (runner/hosted.py) and the
proxy's tool side (runner/toolside.py) with the real components, talking over the
gateway app through httpx.ASGITransport instead of loopback HTTP.

tests/e2e runs the same path with real processes; this keeps it covered by the
fast suites and pins it to the in-process harness's trajectory hash.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest

from flightdeck.canonical.clock import VirtualClock
from flightdeck.cli import compose
from flightdeck.cli.commands import tool_side_parts
from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.errors import ConfigError
from flightdeck.contracts.ports import TrialKey
from flightdeck.proxy.hub import HubCoordinator, HubIncidents, fetch_hub_info, hub_client
from flightdeck.proxy.relay import HubContext
from flightdeck.runner import toolside
from flightdeck.runner.hosted import HostedTrial, HostSettings, ProcessHost
from flightdeck.runner.toolside import SpoolWriter, tool_sessions
from flightdeck.session import FileDraftSpool
from flightdeck_core.sdk_bridge import ClientTransport, serve
from flightdeck_core.transports import memory_pair
from flightdeck_core.types import Transport

REPO = Path(__file__).resolve().parents[4]
HUB = "http://127.0.0.1"
KEY = TrialKey(task="refunds-01", fault_plan="clean", seed=7, trial=0)


@pytest.fixture
def config(tmp_path: Path) -> Path:
    project = tmp_path / "repo"
    project.mkdir()
    text = (REPO / "flightdeck.toml").read_text()
    text = text.replace('fault_plans = "faultplans"', f'fault_plans = "{REPO / "faultplans"}"')
    text = text.replace(
        'salt_file = "~/.config/flightdeck/redaction-salt"', f'salt_file = "{tmp_path / "salt"}"'
    )
    path = project / "flightdeck.toml"
    path.write_text(text)
    return path


@dataclass
class Rig:
    asm: compose.Assembly
    host: ProcessHost
    config: Path

    def open(self, mode: Mode, key: TrialKey = KEY) -> HostedTrial:
        return self.host.open(self.asm.factory.spec("run-1", key, mode))


@pytest.fixture
def rig(config: Path) -> Iterator[Rig]:
    asm = compose.assemble(compose.Request(config_path=config, provider="simulated", corpus="pm"))
    settings = HostSettings(
        cassette_root=asm.paths.cassettes,
        work_root=asm.paths.local / "process",
        fault_plans=asm.paths.fault_plans,
        manifest_info=asm.harness.runner.manifest_info,
    )
    with asm.store:
        yield Rig(asm, ProcessHost(asm.harness.runner.parts, asm.suite, asm.cassettes, settings), config)


class ServerEnd:
    """A memory transport as the tool server's stdio (ServerTransport)."""

    def __init__(self, inner: Transport) -> None:
        self._inner = inner

    async def read_message(self) -> bytes | None:
        return await self._inner.read_message()

    async def write_message(self, message: bytes) -> None:
        await self._inner.write_message(message)

    async def close_write(self) -> None:
        await self._inner.aclose()

    async def aclose(self) -> None:
        await self._inner.aclose()


async def drive(rig: Rig, trial: HostedTrial) -> dict[str, object]:
    """Run the agent against the hosted trajectory and finish it."""
    token, spec = trial.token, trial.spec
    http = httpx.ASGITransport(app=compose.gateway(rig.host))
    async with hub_client(HUB, http) as client:
        hub = HubContext(
            info=await fetch_hub_info(client, token),
            coordinator=HubCoordinator(client, token),
            incidents=HubIncidents(client, token),
        )
        tools = tool_sessions(lambda: tool_side_parts(rig.config))(hub)
        agent_end, proxy_end = memory_pair()
        upstream_end, server_end = memory_pair()
        server = rig.asm.suite.tool_server(spec.subject, trial.state)
        background = [
            asyncio.create_task(serve(server, server_end)),  # type: ignore[arg-type]
            asyncio.create_task(tools.run(proxy_end, ServerEnd(upstream_end))),
        ]
        final = await rig.asm.suite.run_agent(
            spec.agent, spec.task, model_base_url=f"{HUB}/t/{token}/v1", model=spec.model,
            http_transport=http, mcp_transport=ClientTransport(agent_end), sleep=VirtualClock().sleep,
        )  # fmt: skip
        await asyncio.wait_for(asyncio.gather(*background), 30)
        body = json.dumps({"status": final.status, "summary": final.summary})
        response = await client.post(f"/hub/{token}/finish", content=body)
    assert response.status_code == 200
    return dict(response.json())


@pytest.mark.slow
async def test_record_then_replay_matches_the_in_process_harness(rig: Rig) -> None:
    recorded = await drive(rig, rig.open(Mode.RECORD))
    assert recorded["verdict"] == "pass", recorded
    reader = rig.asm.cassettes.reader(rig.asm.factory.ref(KEY))
    assert reader.verify_chain()
    channels = [record.channel.value for record in reader.steps()]
    assert {"model", "tool"} <= set(channels)
    assert recorded["trajectory_hash"] == reader.manifest.trajectory_hash

    replayed = await drive(rig, rig.open(Mode.REPLAY))
    assert (replayed["verdict"], replayed["matched"]) == ("pass", True)
    assert (replayed["model_forwards"], replayed["live_tokens"]) == (0, 0)
    assert replayed["trajectory_hash"] == recorded["trajectory_hash"]

    in_process = rig.asm.factory.in_corpus("inproc").spec("run-2", KEY, Mode.RECORD)
    result = await rig.asm.harness.run_one(in_process)
    assert result.trajectory_hash == recorded["trajectory_hash"]


async def test_finish_is_answered_once_and_then_repeated(rig: Rig) -> None:
    trial = rig.open(Mode.RECORD)
    first = await rig.host.finish(trial.token, None)
    assert first is not None
    payload = json.loads(first)
    assert payload["verdict"] == "errored"
    assert payload["outcome"]["error"] == "the agent declared no final status"
    assert await rig.host.finish(trial.token, None) == first
    # A concluded trajectory no longer routes.
    assert rig.host.get(trial.token) is None
    assert rig.host.info(trial.token) is None
    assert await rig.host.finish("unknown", None) is None
    assert not rig.asm.cassettes.exists(rig.asm.factory.ref(KEY))


async def test_an_incident_from_the_proxy_makes_the_trial_errored(rig: Rig) -> None:
    trial = rig.open(Mode.RECORD)
    http = httpx.ASGITransport(app=compose.gateway(rig.host))
    async with hub_client(HUB, http) as client:
        await HubIncidents(client, trial.token).report("tool server: the stream ended")
        response = await client.post(f"/hub/{trial.token}/finish", content=b'{"status": "done"}')
    outcome = response.json()["outcome"]
    assert (outcome["verdict"], outcome["error"]) == (
        "errored",
        "ToolServerError: tool server: the stream ended",
    )
    assert not rig.asm.cassettes.exists(rig.asm.factory.ref(KEY))


def test_only_record_and_replay_are_hosted(rig: Rig) -> None:
    with pytest.raises(ConfigError, match="records or replays"):
        rig.open(Mode.REPLAY_THEN_LIVE)
    with pytest.raises(ConfigError, match="no task"):
        rig.host.task("absent")


def test_the_proxy_writer_only_appends(tmp_path: Path) -> None:
    writer = SpoolWriter(FileDraftSpool(tmp_path / "spool"))
    with pytest.raises(ConfigError):
        writer.add_spool(tmp_path)
    with pytest.raises(ConfigError):
        writer.finish(lambda trajectory_hash, steps: None)  # type: ignore[arg-type,return-value]


async def test_calls_in_flight_are_abandoned_when_the_agent_hangs_up(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tool server that never answers must not keep the proxy alive once the agent
    has gone: nobody is left to read the answer."""
    monkeypatch.setattr(toolside, "DRAIN_TIMEOUT_S", 0.2)
    trial = rig.open(Mode.RECORD)
    http = httpx.ASGITransport(app=compose.gateway(rig.host))
    async with hub_client(HUB, http) as client:
        hub = HubContext(
            info=await fetch_hub_info(client, trial.token), coordinator=HubCoordinator(client, trial.token)
        )
        tools = tool_sessions(lambda: tool_side_parts(rig.config))(hub)
        agent_end, proxy_end = memory_pair()
        upstream_end, server_end = memory_pair()
        call = b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"lookup_order"}}'
        await agent_end.write_message(call)
        running = asyncio.create_task(tools.run(proxy_end, ServerEnd(upstream_end)))
        assert await server_end.read_message() == call
        await agent_end.aclose()
        await asyncio.wait_for(running, 10)
