"""What happens when processes misbehave: a tool server that reaches for the
network, an agent killed mid-trajectory, a tool server that dies mid-call."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

import pytest
from conftest import SCRIPTS
from procs import PYTHON, Proc, Processes, clean_env, run_agent, start_agent, start_gateway, subject_server

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

CORPUS: Final = "e2e-robust"
REPLY_S: Final = 120.0


def request(message_id: int, method: str, params: Mapping[str, object]) -> bytes:
    body = {"jsonrpc": "2.0", "id": message_id, "method": method, "params": params}
    return json.dumps(body, separators=(",", ":")).encode() + b"\n"


def send(proc: Proc, *lines: bytes) -> None:
    assert proc.popen.stdin is not None
    proc.popen.stdin.write(b"".join(lines))
    proc.popen.stdin.flush()


def replies(proc: Proc, count: int) -> dict[int, dict[str, Any]]:  # Any: JSON-RPC responses
    """The next ``count`` responses, by id; the proxy answers concurrent calls in any order."""
    received = [json.loads(proc.read_line(REPLY_S)) for _ in range(count)]
    return {int(reply["id"]): reply for reply in received}


def tool_text(reply: dict[str, Any]) -> tuple[bool, str]:  # Any: a JSON-RPC response
    result = reply["result"]
    return bool(result.get("isError")), str(result["content"][0]["text"])


def test_the_proxy_guard_refuses_network_sockets_before_connecting(procs: Processes, project: Path) -> None:
    gateway = start_gateway(procs, project, "--task", "refunds-01", "--corpus", CORPUS)
    secrets = {"E2E_SERVICE_API_KEY": "not-a-real-key", "OPENAI_API_KEY": "not-a-real-key", "E2E_PLAIN": "1"}
    command = gateway.proxy_command([PYTHON, str(SCRIPTS / "netcheck_server.py")])
    proxy = procs.start("proxy", command, clean_env(secrets), stdin=True)
    initialize = {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "e2e", "version": "1"},
    }
    send(proxy, request(1, "initialize", initialize))
    assert replies(proxy, 1)[1]["result"]["serverInfo"]["name"] == "netcheck"
    send(
        proxy,
        b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n',
        request(2, "tools/call", {"name": "fetch", "arguments": {}}),
        request(3, "tools/call", {"name": "environment", "arguments": {}}),
    )
    answers = replies(proxy, 2)
    failed, text = tool_text(answers[2])
    # The guard raised when the socket was created, so there was no socket to connect
    # and nothing left the machine.
    assert failed
    assert text.startswith("socket: NetworkBlockedError: flightdeck proxy: tool servers may not create"), text
    _, names = tool_text(answers[3])
    assert set(json.loads(names)).isdisjoint(secrets)
    assert proxy.popen.stdin is not None
    proxy.popen.stdin.close()
    assert proxy.wait(60) == 0, proxy.stderr()
    # The proxy recorded the exchanges into the trajectory's spool.
    assert gateway.spool.read_bytes().count(b"\n") == 4
    gateway.proc.interrupt()


def wait_for(path: Path, timeout: float, proc: Proc) -> None:
    deadline = time.monotonic() + timeout
    while not path.exists():
        assert proc.alive(), f"{proc.name} exited with {proc.popen.poll()}\n{proc.stderr()}"
        assert time.monotonic() < deadline, f"{path} did not appear in {timeout} s"
        time.sleep(0.1)


def test_an_agent_killed_mid_trajectory_leaves_the_gateway_serving_and_no_cassette(
    procs: Processes, project: Path, tmp_path: Path
) -> None:
    gateway = start_gateway(procs, project, "--task", "refunds-01", "--corpus", CORPUS)
    marker = tmp_path / "called"
    shim = [PYTHON, str(SCRIPTS / "shim_server.py"), "hang", str(marker), "--"]
    agent = start_agent(
        procs,
        "refunds-01",
        gateway,
        gateway.proxy_command([*shim, *subject_server("refunds", gateway.state)]),
    )
    wait_for(marker, 240, agent)
    agent.kill()
    assert gateway.proc.alive()
    assert gateway.get(f"/t/{gateway.token}/v1/models").status_code == 200
    assert gateway.get(f"/hub/{gateway.token}/info").status_code == 200
    # Steps were taken (the handshake, the tool list, a model call), but no cassette.
    assert gateway.spool.read_bytes().count(b"\n") >= 3
    assert not (gateway.cassette / "manifest.json").exists()
    assert not (gateway.cassette / "frames.jsonl").exists()
    result = gateway.finish(None)
    assert (result["verdict"], result["outcome"]["error"]) == (
        "errored",
        "the agent declared no final status",
    )
    assert result["cassette"] is None
    assert not gateway.cassette.exists() or not any(gateway.cassette.iterdir())
    assert gateway.proc.alive()
    gateway.proc.interrupt()


def test_a_tool_server_that_exits_mid_call_is_an_infrastructure_error(
    procs: Processes, project: Path, tmp_path: Path
) -> None:
    gateway = start_gateway(procs, project, "--task", "refunds-01", "--corpus", CORPUS)
    marker = tmp_path / "called"
    shim = [PYTHON, str(SCRIPTS / "shim_server.py"), "exit", str(marker), "--"]
    agent = run_agent(
        procs,
        "refunds-01",
        gateway,
        gateway.proxy_command([*shim, *subject_server("refunds", gateway.state)]),
        timeout=120,
    )
    assert marker.exists()
    # The agent stopped instead of hanging (run_agent fails the test after the
    # timeout). Whatever it concluded about the broken call, the trial is errored,
    # not counted against the agent (I5).
    result = gateway.finish(agent.final)
    assert result["verdict"] == "errored", result
    assert result["outcome"]["error"].startswith("ToolServerError: tool server: "), result
    assert not (gateway.cassette / "manifest.json").exists()
    gateway.proc.interrupt()
