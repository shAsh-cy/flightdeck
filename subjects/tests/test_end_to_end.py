"""End to end: the loop agent on every task, against the real server, with a model that
follows the task's reference script; the suite object; and process mode."""

from __future__ import annotations

import json
import sys
import threading
import types
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from flightdeck_subjects.agents.loop.__main__ import config_from_env, main
from flightdeck_subjects.checkers import check, outcome
from flightdeck_subjects.errors import AgentConfigError, UnknownAgentError, UnknownSubjectError
from flightdeck_subjects.suite import SUITE
from flightdeck_subjects.tasks import TASKS


@pytest.mark.parametrize("task_id", sorted(TASKS))
async def test_reference_script_passes(fakes: Any, harness: Any, task_id: str) -> None:
    task = TASKS[task_id]
    model = fakes.ScriptedModel([fakes.ScriptFollower(task)])
    status, state, sleeps = await harness.run(task_id, model)
    result = check(task_id, state, status)
    verdict = outcome(task, result, status)
    assert verdict.verdict == "pass", (status, result.details)
    assert status.status == task.expected_status
    assert len(model.requests) == len(task.script) + (0 if task.expected_status == "failed" else 1)
    assert sleeps.calls == []


async def test_suite_runs_the_loop_agent(fakes: Any, tmp_path: Path) -> None:
    state = tmp_path / "s.db"
    SUITE.seed_state("catalog-07", state)
    model = fakes.ScriptedModel([fakes.ScriptFollower(TASKS["catalog-07"])])
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    final = await SUITE.run_agent(
        "loop",
        "catalog-07",
        model_base_url="http://model.test/v1",
        model="m",
        http_transport=model.transport,
        mcp_transport=SUITE.tool_server("catalog", state),
        sleep=sleep,
    )
    assert final.status == "done"
    assert SUITE.check("catalog-07", state, final).passed


async def test_suite_rejects_unknown_names(tmp_path: Path) -> None:
    async def sleep(seconds: float) -> None:
        return None

    with pytest.raises(UnknownAgentError):
        await SUITE.run_agent(
            "graph",
            "catalog-07",
            model_base_url="",
            model="",
            http_transport=None,
            mcp_transport=None,
            sleep=sleep,
        )
    with pytest.raises(UnknownSubjectError):
        SUITE.tool_server("weather", tmp_path / "s.db")


def test_suite_tasks_and_commands(tmp_path: Path) -> None:
    assert [t.id for t in SUITE.tasks()] == list(TASKS)
    assert SUITE.tool_server_command("calendar", tmp_path / "s.db") == [
        sys.executable,
        "-m",
        "flightdeck_subjects.servers.calendar",
        "--state",
        str(tmp_path / "s.db"),
    ]


def test_simulated_policy_is_imported_lazily(monkeypatch: pytest.MonkeyPatch) -> None:
    module = types.ModuleType("flightdeck_subjects.simulated")
    module.make_policy = lambda tasks: ("policy", len(tasks))  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "flightdeck_subjects.simulated", module)
    assert SUITE.simulated_policy() == ("policy", 24)


# ---------------------------------------------------------------- process mode


def test_config_from_env() -> None:
    env = {
        "OPENAI_BASE_URL": "http://127.0.0.1:9/v1",
        "AGENT_MODEL": "m",
        "AGENT_MCP_COMMAND": '["python", "-m", "x"]',
    }
    config = config_from_env(env, "2026-07-28")
    assert (config.mcp_server, config.api_key, config.era) == (["python", "-m", "x"], "unused", "2026-07-28")
    assert config_from_env(env | {"OPENAI_API_KEY": "k"}, "x").api_key == "k"
    for broken in ({"AGENT_MODEL": ""}, {"AGENT_MCP_COMMAND": "python x"}, {"AGENT_MCP_COMMAND": '["a", 1]'}):
        with pytest.raises(AgentConfigError):
            config_from_env(env | broken, "x")


def test_main_fails_cleanly_without_configuration(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    assert main(["--task", "refunds-01"]) == 1
    assert capsys.readouterr().out == ""
    assert main(["--task", "nope-01"]) == 1


@pytest.fixture
def model_server(fakes: Any) -> Iterator[str]:
    """A loopback HTTP server answering chat completions with the script of refunds-01."""
    follower = fakes.ScriptFollower(TASKS["refunds-01"])

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            reply = json.dumps(follower(body)).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *args: object) -> None:
            return None

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.mark.slow
def test_process_mode_over_stdio(
    model_server: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = tmp_path / "s.db"
    SUITE.seed_state("refunds-01", state)
    monkeypatch.setenv("OPENAI_BASE_URL", model_server)
    monkeypatch.setenv("AGENT_MODEL", "scripted")
    monkeypatch.setenv("AGENT_MCP_COMMAND", json.dumps(SUITE.tool_server_command("refunds", state)))
    assert main(["--task", "refunds-01"]) == 0
    last = capsys.readouterr().out.strip().splitlines()[-1]
    final = json.loads(last)
    assert final == {"status": "done", "summary": "scripted"}
    assert check("refunds-01", state, types.SimpleNamespace(status="done")).passed


@pytest.mark.slow
@pytest.mark.parametrize("task_id", ["catalog-03", "calendar-02"])
async def test_stateless_era_over_stdio(fakes: Any, harness: Any, task_id: str) -> None:
    state = harness.seed(task_id)
    command = SUITE.tool_server_command(TASKS[task_id].subject, state)
    model = fakes.ScriptedModel([fakes.ScriptFollower(TASKS[task_id])])
    status, _, _ = await harness.run(task_id, model, mcp=command, state=state)
    assert status.status == "done"
    assert check(task_id, state, status).passed
