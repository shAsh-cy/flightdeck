"""Process mode over MCP Streamable HTTP: ``flightdeck proxy --upstream URL`` in one event loop.

The gateway host runs in process behind httpx.ASGITransport, as in
test_process_mode.py. The proxy (run_http_proxy with the real composition) and the
subject's tool server (its MCP SDK server's Streamable HTTP app) listen on real
loopback sockets, and the subject's agent talks to the proxy with the MCP SDK's
Streamable HTTP client. Record, then strict replay with the tool server stopped.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest

from flightdeck.canonical.clock import VirtualClock
from flightdeck.cli import compose
from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.contracts.ports import TrialKey
from flightdeck.gateway.server import serve_gateway
from flightdeck.proxy.http_main import HttpProxyOptions, Listening, run_http_proxy
from flightdeck.proxy.hub import hub_client
from flightdeck.runner.hosted import HostedTrial, HostSettings, ProcessHost
from flightdeck_core.local_callers import AsgiApp, Receive, Scope, Send

REPO = Path(__file__).resolve().parents[4]
HUB = "http://127.0.0.1"
SEED = 20261219
STATEFUL = TrialKey(task="refunds-01", fault_plan="clean", seed=SEED, trial=0)
STATELESS = TrialKey(task="calendar-01", fault_plan="clean", seed=SEED, trial=0)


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

    def open(self, mode: Mode, key: TrialKey) -> HostedTrial:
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


class Counting:
    """Counts the requests the tool server receives."""

    def __init__(self, app: AsgiApp) -> None:
        self.app = app
        self.posts = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] == "POST":
            self.posts += 1
        await self.app(scope, receive, send)


@contextlib.asynccontextmanager
async def tool_server(rig: Rig, trial: HostedTrial) -> AsyncIterator[tuple[str, Counting]]:
    server = rig.asm.suite.tool_server(trial.spec.subject, trial.state)
    app = server.streamable_http_app()  # type: ignore[attr-defined]
    counting = Counting(app)
    async with app.router.lifespan_context(app):
        running = await serve_gateway(counting, 0)
        try:
            yield f"{running.url}/mcp", counting
        finally:
            await running.aclose()


async def _serve(app: AsgiApp, port: int, /) -> Listening:
    return await serve_gateway(app, port)


async def drive(rig: Rig, trial: HostedTrial, upstream_url: str) -> dict[str, object]:
    """Run the agent through the HTTP proxy against the hosted trajectory and finish it."""
    token, spec = trial.token, trial.spec
    http = httpx.ASGITransport(app=compose.gateway(rig.host))
    finals = []

    async def agent(listening: Listening) -> None:
        final = await rig.asm.suite.run_agent(
            spec.agent, spec.task, model_base_url=f"{HUB}/t/{token}/v1", model=spec.model,
            http_transport=http, mcp_transport=f"{listening.url}/mcp", sleep=VirtualClock().sleep,
        )  # fmt: skip
        finals.append(final)

    options = HttpProxyOptions(
        upstream_url=upstream_url,
        hub_url=HUB,
        token=token,
        session_factory=compose.http_proxy_sessions(rig.config),
        serve=_serve,
        until=agent,
        hub_transport=http,
    )
    assert await run_http_proxy(options) == ExitCode.OK
    body = json.dumps({"status": finals[0].status, "summary": finals[0].summary})
    async with hub_client(HUB, http) as client:
        response = await client.post(f"/hub/{token}/finish", content=body)
    assert response.status_code == 200
    return dict(response.json())


def _tool_steps(rig: Rig, key: TrialKey) -> list[object]:
    reader = rig.asm.cassettes.reader(rig.asm.factory.ref(key))
    assert reader.verify_chain()
    return [record for record in reader.steps() if record.channel.value == "tool"]


async def record_and_replay(rig: Rig, key: TrialKey) -> tuple[dict[str, object], dict[str, object]]:
    trial = rig.open(Mode.RECORD, key)
    async with tool_server(rig, trial) as (url, counting):
        recorded = await drive(rig, trial, url)
    assert counting.posts > 0
    # The tool server is gone: replay must not need it.
    replayed = await drive(rig, rig.open(Mode.REPLAY, key), url)
    return recorded, replayed


@pytest.mark.slow
@pytest.mark.parametrize("key", [STATEFUL, STATELESS], ids=["stateful", "stateless"])
async def test_record_then_strict_replay_round_trips(rig: Rig, key: TrialKey) -> None:
    recorded, replayed = await record_and_replay(rig, key)
    assert recorded["verdict"] == "pass", recorded
    assert (replayed["verdict"], replayed["matched"]) == ("pass", True), replayed
    assert (replayed["model_forwards"], replayed["live_tokens"]) == (0, 0)
    assert replayed["trajectory_hash"] == recorded["trajectory_hash"]
    steps = _tool_steps(rig, key)
    methods = [step.request.method for step in steps]  # type: ignore[attr-defined]
    era_header = dict(steps[-1].request.headers).get("mcp-protocol-version")  # type: ignore[attr-defined]
    if key is STATEFUL:
        assert methods[:2] == ["initialize", "notifications/initialized"]
        assert era_header == "2025-11-25"
    else:
        assert "initialize" not in methods
        assert era_header == "2026-07-28"
    for step in steps:
        assert "mcp-session-id" not in dict(step.request.headers)  # type: ignore[attr-defined]
    answers = [step.response for step in steps if step.response is not None]  # type: ignore[attr-defined]
    assert {answer.status for answer in answers} == {200}
    formats = {dict(answer.headers)["content-type"] for answer in answers}
    # The SDK's stateful transport answers with events; its stateless one with JSON.
    assert formats == ({"text/event-stream"} if key is STATEFUL else {"application/json"})


@pytest.mark.slow
async def test_a_tool_fault_on_this_transport_is_recorded_and_replayed(rig: Rig) -> None:
    key = TrialKey(task="refunds-01", fault_plan="tool-timeout_after_commit-30", seed=SEED, trial=0)
    recorded, replayed = await record_and_replay(rig, key)
    assert recorded["verdict"] in {"pass", "fail"}, recorded
    assert (replayed["verdict"], replayed["matched"]) == (recorded["verdict"], True), replayed
    assert replayed["trajectory_hash"] == recorded["trajectory_hash"]
    faulted = [step for step in _tool_steps(rig, key) if step.faults]  # type: ignore[attr-defined]
    assert faulted, "the plan and seed inject at least one tool fault"
    assert {fault.operator for step in faulted for fault in step.faults} == {"timeout_after_commit"}  # type: ignore[attr-defined]
    for step in faulted:
        assert b'"code":-32001' in step.response.body.text.encode()  # type: ignore[attr-defined]


@pytest.mark.slow
async def test_an_unreachable_tool_server_makes_the_trial_errored(rig: Rig) -> None:
    trial = rig.open(Mode.RECORD, STATELESS)
    async with tool_server(rig, trial) as (url, _):
        pass
    http = httpx.ASGITransport(app=compose.gateway(rig.host))
    failures: list[BaseException] = []

    async def agent(listening: Listening) -> None:
        try:
            await rig.asm.suite.run_agent(
                trial.spec.agent, trial.spec.task, model_base_url=f"{HUB}/t/{trial.token}/v1",
                model=trial.spec.model, http_transport=http, mcp_transport=f"{listening.url}/mcp",
                sleep=VirtualClock().sleep,
            )  # fmt: skip
        except Exception as exc:  # noqa: BLE001 - the agent's own failure is not what is tested
            failures.append(exc)

    options = HttpProxyOptions(
        upstream_url=url,
        hub_url=HUB,
        token=trial.token,
        session_factory=compose.http_proxy_sessions(rig.config),
        serve=_serve,
        until=agent,
        hub_transport=http,
    )
    assert await run_http_proxy(options) == ExitCode.OK
    async with hub_client(HUB, http) as client:
        response = await client.post(f"/hub/{trial.token}/finish", content=b'{"status": "done"}')
    outcome = response.json()["outcome"]
    assert outcome["verdict"] == "errored"
    assert outcome["error"].startswith("ToolServerError: tool server: ToolServerError: the tool server at")
