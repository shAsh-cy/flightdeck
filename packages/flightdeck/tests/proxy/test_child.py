"""Starting the tool server: environment scrubbing, resource limits, the socket guard."""

from __future__ import annotations

import importlib.util
import json
import os
import platform
import socket
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from flightdeck.contracts.errors import ConfigError, ToolServerError
from flightdeck.proxy import ResourceLimits, child, child_environment, spawn_tool_server
from flightdeck.proxy.child import GUARD_DIR

resource = pytest.importorskip("resource", reason="no resource limits on this system")

PARENT = {
    "PATH": "/usr/bin:/bin",
    "HOME": "/home/dev",
    "LANG": "C.UTF-8",
    "TMPDIR": "/tmp",
    "GROQ_API_KEY": "gsk_secret",
    "OPENROUTER_API_KEY": "sk-or-secret",
    "GITHUB_TOKEN": "ghp_secret",
    "AWS_SECRET": "aws_secret",
    "SSH_AUTH_SOCK": "/run/ssh",
    "VIRTUAL_ENV": "/venv",
}


def test_environment_keeps_only_the_allow_list() -> None:
    env = child_environment(PARENT, Path("/guard"))
    assert env == {
        "PATH": "/usr/bin:/bin",
        "HOME": "/home/dev",
        "LANG": "C.UTF-8",
        "TMPDIR": "/tmp",
        "PYTHONPATH": "/guard",
    }


def test_guard_directory_goes_first_on_an_existing_pythonpath() -> None:
    env = child_environment({"PYTHONPATH": "/srv/lib"}, Path("/guard"))
    assert env["PYTHONPATH"] == f"/guard{os.pathsep}/srv/lib"


def test_credential_names_are_dropped_even_when_allow_listed() -> None:
    parent = {"MY_API_KEY": "x", "session_token": "y", "DB_SECRET": "z", "PATH": "/bin"}
    env = child_environment(parent, Path("/g"), allow=("MY_API_KEY", "session_token", "DB_SECRET", "PATH"))
    assert set(env) == {"PATH", "PYTHONPATH"}


def test_default_guard_directory_holds_sitecustomize() -> None:
    assert (GUARD_DIR / "sitecustomize.py").is_file()
    assert child_environment({})["PYTHONPATH"] == str(GUARD_DIR)


def test_a_system_without_resource_limits_says_so(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    assert ResourceLimits().applier() is not None
    monkeypatch.setattr(child, "HAS_RESOURCE_LIMITS", False)
    with caplog.at_level("WARNING", logger="flightdeck.proxy.child"):
        assert ResourceLimits().applier() is None
    assert "resource limits are not available" in caplog.text


@pytest.mark.slow
def test_the_cli_loads_where_the_resource_module_does_not_exist() -> None:
    """As on Windows. The import used to fail there, and with it every command."""
    script = (
        "import sys; sys.modules['resource'] = None\n"
        "import os; [delattr(os, n) for n in ('O_NOFOLLOW', 'O_CLOEXEC', 'O_NONBLOCK')]\n"
        "from flightdeck.cli.main import main; sys.exit(main(['--help']))"
    )
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


def test_limits_are_lowered_to_the_configured_values() -> None:
    hard = {
        resource.RLIMIT_AS: resource.RLIM_INFINITY,
        resource.RLIMIT_NOFILE: 128,
        resource.RLIMIT_CPU: 10_000,
    }
    applied: dict[int, tuple[int, int]] = {}
    ResourceLimits().apply(lambda which: (0, hard[which]), applied.__setitem__)
    assert applied == {
        resource.RLIMIT_AS: (4 * 1024**3, 4 * 1024**3),
        # An unprivileged process cannot raise its hard limit, so the lower one stays.
        resource.RLIMIT_NOFILE: (128, 128),
        resource.RLIMIT_CPU: (600, 600),
    }


def test_a_refused_limit_is_reported_and_the_others_hold(
    capfd: pytest.CaptureFixture[str],
) -> None:
    applied: dict[int, tuple[int, int]] = {}

    def setrlimit(which: int, value: tuple[int, int]) -> None:
        if which == resource.RLIMIT_AS:
            raise ValueError("current limit exceeds maximum limit")
        applied[which] = value

    ResourceLimits().apply(lambda _: (0, resource.RLIM_INFINITY), setrlimit)
    assert applied == {resource.RLIMIT_NOFILE: (256, 256), resource.RLIMIT_CPU: (600, 600)}
    assert capfd.readouterr().err == (
        "flightdeck proxy: this system refuses the limit on address space; the tool server runs without it\n"
    )


async def test_empty_command_is_a_configuration_error() -> None:
    with pytest.raises(ConfigError):
        await spawn_tool_server((), {}, ResourceLimits())


async def test_missing_executable_is_a_tool_server_error(tmp_path: Path) -> None:
    with pytest.raises(ToolServerError, match="cannot start tool server"):
        await spawn_tool_server((str(tmp_path / "absent"),), {}, ResourceLimits())


def load_guard(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """Import the guard without installing its hook in the test process: audit hooks
    cannot be removed, and the test process needs loopback sockets."""
    installed: list[object] = []
    monkeypatch.setattr(sys, "addaudithook", installed.append)
    spec = importlib.util.spec_from_file_location("guard_under_test", GUARD_DIR / "sitecustomize.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert installed == [module.block_inet]
    return module


@pytest.mark.parametrize("family", [socket.AF_INET, socket.AF_INET6])
def test_guard_blocks_creating_internet_sockets(monkeypatch: pytest.MonkeyPatch, family: int) -> None:
    guard = load_guard(monkeypatch)
    with pytest.raises(PermissionError, match="may not create network sockets"):
        guard.block_inet("socket.__new__", (None, family, socket.SOCK_STREAM, 0))


def test_guard_allows_unix_sockets_and_other_events(monkeypatch: pytest.MonkeyPatch) -> None:
    guard = load_guard(monkeypatch)
    guard.block_inet("socket.__new__", (None, socket.AF_UNIX, socket.SOCK_STREAM, 0))
    guard.block_inet("open", ("/etc/hosts", "r", 0))

    class Unix:
        family = socket.AF_UNIX

    guard.block_inet("socket.connect", (Unix(), "/run/sock"))


@pytest.mark.parametrize("event", ["socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg"])
def test_guard_blocks_using_an_inherited_internet_socket(monkeypatch: pytest.MonkeyPatch, event: str) -> None:
    guard = load_guard(monkeypatch)

    class Inet:
        family = socket.AF_INET

    with pytest.raises(PermissionError, match="may not use network sockets"):
        guard.block_inet(event, (Inet(), ("93.184.216.34", 80)))


CHILD_SCRIPT = r"""
import json, os, resource, socket, sys
def attempt(family):
    try:
        socket.socket(family, socket.SOCK_STREAM).close()
    except PermissionError as exc:
        return "blocked: " + str(exc)
    return "created"
a, b = socket.socketpair()
a.close(); b.close()
report = {
    "inet": attempt(socket.AF_INET),
    "inet6": attempt(socket.AF_INET6),
    "env": sorted(os.environ),
    "nofile": resource.getrlimit(resource.RLIMIT_NOFILE),
    "cpu": resource.getrlimit(resource.RLIMIT_CPU),
    "as": resource.getrlimit(resource.RLIMIT_AS),
}
sys.stdout.write(json.dumps(report))
"""


async def test_a_python_server_started_by_the_proxy_has_no_network_and_no_keys() -> None:
    parent = {**PARENT, "PATH": os.environ["PATH"]}
    passed = child_environment(parent)
    process = await spawn_tool_server((sys.executable, "-c", CHILD_SCRIPT), passed, ResourceLimits())
    stdout, _ = await process.communicate()
    assert process.returncode == 0
    report = json.loads(stdout)
    assert report["inet"].startswith("blocked: flightdeck proxy")
    assert report["inet6"].startswith("blocked: flightdeck proxy")
    assert not [name for name in report["env"] if name.endswith(("_KEY", "_TOKEN", "_SECRET"))]
    assert set(passed) <= {"PATH", "HOME", "LANG", "TMPDIR", "PYTHONPATH"}
    # Python and macOS each set one variable of their own in the new process.
    assert set(report["env"]) - set(passed) <= {"LC_CTYPE", "__CF_USER_TEXT_ENCODING"}
    assert report["nofile"] == [256, 256]
    assert report["cpu"] == [600, 600]
    if platform.system() == "Linux":  # macOS refuses this one
        assert report["as"] == [4 * 1024**3, 4 * 1024**3]


@pytest.mark.parametrize(
    ("event", "args"),
    [
        ("socket.getaddrinfo", ("example.com", 443, 0, 0, 0)),
        ("socket.gethostbyname", ("example.com",)),
        ("socket.gethostbyname_ex", ("example.com",)),
        ("socket.gethostbyaddr", ("192.0.2.1",)),
    ],
)
def test_guard_blocks_name_lookups(
    monkeypatch: pytest.MonkeyPatch, event: str, args: tuple[object, ...]
) -> None:
    """A lookup carries data out through the resolver even with no socket of the server's own."""
    guard = load_guard(monkeypatch)
    with pytest.raises(PermissionError, match="may not resolve names"):
        guard.block_inet(event, args)
