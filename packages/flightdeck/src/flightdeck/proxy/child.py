"""Starting the wrapped tool server: no shell, a scrubbed environment, resource limits
and a network guard for Python servers.

None of this is an OS sandbox. The audit hook only sees Python-level socket
calls; native code or a non-Python server can still reach the network, and the
limits only bound runaway resource use. Run untrusted servers in an OS-level
sandbox (docs/THREAT_MODEL.md, residual risks).
"""

from __future__ import annotations

import asyncio
import os
import resource
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from flightdeck.contracts.errors import ConfigError, ToolServerError

__all__ = [
    "ENV_ALLOW_LIST",
    "GUARD_DIR",
    "MAX_MESSAGE_BYTES",
    "SECRET_SUFFIXES",
    "ResourceLimits",
    "child_environment",
    "spawn_tool_server",
]

GUARD_DIR: Final = Path(__file__).resolve().parent / "guard"
"""Holds sitecustomize.py, the audit hook that blocks internet sockets."""
ENV_ALLOW_LIST: Final = ("PATH", "HOME", "LANG", "LC_ALL", "PYTHONPATH", "SYSTEMROOT", "TMPDIR")
SECRET_SUFFIXES: Final = ("_KEY", "_TOKEN", "_SECRET")
MAX_MESSAGE_BYTES: Final = 64 * 1024 * 1024
"""Longest stdio line read from either side; asyncio's default of 64 KiB is too
small for tool results."""

type _GetLimit = Callable[[int], tuple[int, int]]
type _SetLimit = Callable[[int, tuple[int, int]], None]


def child_environment(
    parent: Mapping[str, str], guard_dir: Path = GUARD_DIR, allow: Collection[str] = ENV_ALLOW_LIST
) -> dict[str, str]:
    """The tool server's environment: allow-listed names only, never a credential-like
    name, with the guard directory first on PYTHONPATH."""
    env = {
        name: value
        for name, value in parent.items()
        if name in allow and not name.upper().endswith(SECRET_SUFFIXES)
    }
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(guard_dir), env.get("PYTHONPATH"))))
    return env


@dataclass(frozen=True, slots=True, kw_only=True)
class ResourceLimits:
    """Soft and hard limits applied in the child before it execs the server."""

    address_space_bytes: int = 4 * 1024**3
    open_files: int = 256
    cpu_seconds: int = 600

    def apply(
        self, getrlimit: _GetLimit = resource.getrlimit, setrlimit: _SetLimit = resource.setrlimit
    ) -> None:
        """Lower each limit to the configured value. Never raises one: an unprivileged
        process cannot exceed its current hard limit, so that is kept when lower."""
        for which, value in (
            (resource.RLIMIT_AS, self.address_space_bytes),
            (resource.RLIMIT_NOFILE, self.open_files),
            (resource.RLIMIT_CPU, self.cpu_seconds),
        ):
            _, hard = getrlimit(which)
            capped = value if hard == resource.RLIM_INFINITY else min(value, hard)
            setrlimit(which, (capped, capped))


async def spawn_tool_server(
    command: Sequence[str], env: Mapping[str, str], limits: ResourceLimits
) -> asyncio.subprocess.Process:
    """Start ``command`` with pipes on stdin and stdout; stderr is inherited so the
    server's logs reach whoever reads the proxy's stderr."""
    if not command:
        raise ConfigError("no tool server command given")
    try:
        return await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            env=dict(env),
            limit=MAX_MESSAGE_BYTES,
            # Limits must be in place before the server's first instruction; prlimit
            # after the spawn would race with it. apply only calls get/setrlimit.
            preexec_fn=limits.apply,
        )
    except OSError as exc:
        raise ToolServerError(f"cannot start tool server {command[0]!r}: {exc.strerror}") from exc
