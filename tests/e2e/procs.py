"""Real processes for the e2e tests.

Every process starts in its own session, in a folder under pytest's base
temporary directory, with stderr in a log file. ``Processes`` kills every
process group it started, and ``strays`` finds anything still running in that
temporary tree (tool servers and proxies start their own sessions, so killing a
group is not enough on its own).
"""

from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

import httpx

PYTHON: Final = sys.executable
FLIGHTDECK: Final = str(Path(sys.executable).parent / "flightdeck")
STARTUP_S: Final = 120.0
"""Bound on a gateway's start-up. Python start-up alone takes seconds on a slow machine."""
STOP_S: Final = 30.0
_PROXY_VARIABLES: Final = frozenset({"http_proxy", "https_proxy", "all_proxy", "no_proxy"})


def clean_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """This environment without HTTP proxy settings, so loopback traffic stays direct."""
    env = {name: value for name, value in os.environ.items() if name.lower() not in _PROXY_VARIABLES}
    return env | dict(extra or {})


@dataclass
class Proc:
    """One started process. Standard output is read by a thread into a queue of lines."""

    name: str
    popen: subprocess.Popen[bytes]
    stderr_path: Path
    lines: queue.Queue[str | None] = field(default_factory=queue.Queue)

    def __post_init__(self) -> None:
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        stream = self.popen.stdout
        if stream is not None:
            for line in iter(stream.readline, b""):
                self.lines.put(line.decode("utf-8", errors="replace").rstrip("\n"))
        self.lines.put(None)

    def read_line(self, timeout: float) -> str:
        """The next line of standard output, failing the test on a timeout or end of stream."""
        try:
            line = self.lines.get(timeout=timeout)
        except queue.Empty:
            raise AssertionError(f"{self.name}: no output in {timeout} s\n{self.stderr()}") from None
        if line is None:
            raise AssertionError(f"{self.name}: exited with {self.popen.poll()}\n{self.stderr()}")
        return line

    def output(self) -> list[str]:
        """Every line read so far; call after the process has exited."""
        lines: list[str] = []
        while True:
            try:
                line = self.lines.get(timeout=5)
            except queue.Empty:
                return lines
            if line is None:
                return lines
            lines.append(line)

    def wait(self, timeout: float) -> int:
        try:
            return self.popen.wait(timeout)
        except subprocess.TimeoutExpired:
            self.kill()
            raise AssertionError(f"{self.name}: still running after {timeout} s\n{self.stderr()}") from None

    def stderr(self) -> str:
        return self.stderr_path.read_text(errors="replace")[-4000:] if self.stderr_path.exists() else ""

    def alive(self) -> bool:
        return self.popen.poll() is None

    def kill(self) -> None:
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(self.popen.pid, signal.SIGKILL)
        with suppress(subprocess.TimeoutExpired):
            self.popen.wait(10)

    def interrupt(self) -> int:
        """SIGINT, as a user's Ctrl-C; killed if it does not stop within STOP_S."""
        with suppress(ProcessLookupError):
            self.popen.send_signal(signal.SIGINT)
        return self.wait(STOP_S)


class Processes:
    """Starts processes in ``cwd`` and kills all of them on ``close``."""

    def __init__(self, cwd: Path, logs: Path) -> None:
        self.cwd = cwd
        self.logs = logs
        self.started: list[Proc] = []
        logs.mkdir(parents=True, exist_ok=True)

    def start(
        self, name: str, argv: Sequence[str], env: Mapping[str, str] | None = None, *, stdin: bool = False
    ) -> Proc:
        stderr_path = self.logs / f"{len(self.started):02d}-{name}.stderr"
        with stderr_path.open("wb") as stderr:
            popen = subprocess.Popen(
                list(argv),
                cwd=self.cwd,
                env=dict(env if env is not None else clean_env()),
                stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=stderr,
                start_new_session=True,
            )
        proc = Proc(name, popen, stderr_path)
        self.started.append(proc)
        return proc

    def close(self) -> None:
        for proc in self.started:
            proc.kill()


def _cwd(pid: str) -> str:
    try:
        return str(Path(f"/proc/{pid}/cwd").readlink())
    except OSError:
        return ""


def _cmdline(pid: str) -> str:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        return ""


def processes_under(root: Path) -> Iterator[tuple[int, str]]:
    """(pid, command line) of every live process, other than this one, whose working
    folder or command line is inside ``root``. Zombies have neither and are skipped."""
    marker = str(root)
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        cmdline = _cmdline(entry.name)
        if cmdline and (marker in cmdline or _cwd(entry.name).startswith(marker)):
            yield int(entry.name), cmdline


def strays(root: Path, grace_s: float) -> list[str]:
    """Processes still running under ``root`` after ``grace_s`` seconds (proxies and
    tool servers exit on end of input, which can take a few seconds); they are killed."""
    deadline = time.monotonic() + grace_s
    while (found := list(processes_under(root))) and time.monotonic() < deadline:
        time.sleep(0.2)
    for pid, _ in found:
        with suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGKILL)
    return [cmdline for _, cmdline in found]


# ---------------------------------------------------------------- flightdeck as a user runs it


def cli(
    project: Path, *args: str, timeout: float = 300.0, env: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run ``flightdeck --config <project>/flightdeck.toml ARGS`` to completion."""
    argv = [FLIGHTDECK, "--config", str(project / "flightdeck.toml"), *args]
    return subprocess.run(
        argv,
        cwd=project,
        env=dict(env if env is not None else clean_env()),
        capture_output=True,
        text=True,
        timeout=timeout,
        start_new_session=True,
        check=False,
    )


def json_out(run: subprocess.CompletedProcess[str]) -> Any:  # Any: a JSON document
    """The one JSON document a --json command prints."""
    assert run.stdout.strip(), f"no output; stderr:\n{run.stderr[-4000:]}"
    return json.loads(run.stdout)


@dataclass
class Gateway:
    """``flightdeck gateway --task ...`` hosting one trajectory."""

    proc: Proc
    doc: dict[str, Any]  # Any: the gateway's JSON start-up document
    project: Path

    @property
    def hub(self) -> str:
        return str(self.doc["hub"])

    @property
    def token(self) -> str:
        return str(self.doc["token"])

    @property
    def state(self) -> Path:
        return Path(self.doc["state"])

    @property
    def cassette(self) -> Path:
        return Path(self.doc["cassette"])

    @property
    def spool(self) -> Path:
        return self.state.parent / "tool-steps.spool"

    def proxy_command(self, server: Sequence[str]) -> list[str]:
        """The MCP server command the agent is given: the tool server behind the proxy."""
        config = str(self.project / "flightdeck.toml")
        return [
            FLIGHTDECK,
            "--config",
            config,
            "proxy",
            "--hub",
            self.hub,
            "--token",
            self.token,
            "--",
            *server,
        ]

    def finish(self, final: str | None) -> dict[str, Any]:  # Any: the gateway's JSON result
        """Send the agent's final status line (None: it declared none) and return the result."""
        url = f"{self.hub}/hub/{self.token}/finish"
        response = httpx.post(url, content=(final or "").encode(), timeout=60, trust_env=False)
        assert response.status_code == 200, response.text
        return dict(response.json())

    def get(self, path: str) -> httpx.Response:
        return httpx.get(f"{self.hub}{path}", timeout=30, trust_env=False)


def start_gateway(procs: Processes, project: Path, *args: str) -> Gateway:
    argv = [FLIGHTDECK, "--config", str(project / "flightdeck.toml"), "gateway", "--json", *args]
    proc = procs.start("gateway", argv)
    doc = json.loads(proc.read_line(STARTUP_S))
    return Gateway(proc=proc, doc=doc, project=project)


def subject_server(subject: str, state: Path) -> list[str]:
    return [PYTHON, "-m", f"flightdeck_subjects.servers.{subject}", "--state", str(state)]


@dataclass(frozen=True)
class AgentRun:
    returncode: int
    final: str | None
    """The final status JSON line the agent printed, if it printed one."""
    stderr: str


def start_agent(procs: Processes, task: str, gateway: Gateway, mcp_command: Sequence[str]) -> Proc:
    """``python -m flightdeck_subjects.agents.loop --task TASK`` against the gateway."""
    env = clean_env(
        {
            "OPENAI_BASE_URL": str(gateway.doc["model_base_url"]),
            "AGENT_MODEL": str(gateway.doc["model"]),
            "AGENT_MCP_COMMAND": json.dumps(list(mcp_command)),
        }
    )
    return procs.start("agent", [PYTHON, "-m", "flightdeck_subjects.agents.loop", "--task", task], env)


def run_agent(
    procs: Processes, task: str, gateway: Gateway, mcp_command: Sequence[str], timeout: float = 300.0
) -> AgentRun:
    """Run the agent to completion; killed and failed after ``timeout`` seconds."""
    proc = start_agent(procs, task, gateway, mcp_command)
    code = proc.wait(timeout)
    lines = proc.output()
    final = lines[-1] if code == 0 and lines else None
    return AgentRun(returncode=code, final=final, stderr=proc.stderr())
