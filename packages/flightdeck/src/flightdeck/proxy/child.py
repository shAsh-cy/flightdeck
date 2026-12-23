"""Starting the wrapped tool server: no shell, a scrubbed environment, resource limits
and a network guard for Python servers.

None of this is an OS sandbox. The audit hook only sees Python-level socket
calls; native code or a non-Python server can still reach the network, and the
limits only bound runaway resource use. Run untrusted servers in an OS-level
sandbox (docs/THREAT_MODEL.md, residual risks).
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import os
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

HAS_RESOURCE_LIMITS: Final = importlib.util.find_spec("resource") is not None
"""False on Windows, which has no setrlimit."""

_WITHOUT: Final = b"; the tool server runs without it\n"

type _GetLimit = Callable[[int], tuple[int, int]]
type _SetLimit = Callable[[int, tuple[int, int]], None]

logger = logging.getLogger(__name__)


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

    def applier(self) -> Callable[[], None] | None:
        """What the child runs before the server starts, or None where the system has no
        resource limits, which is logged: a runaway server is then not bounded."""
        if not HAS_RESOURCE_LIMITS:
            logger.warning("resource limits are not available on this system; the tool server runs without")
            return None
        # Imported before the fork: the child must not import anything.
        import resource  # noqa: PLC0415 - Unix only

        return lambda: self.apply(resource.getrlimit, resource.setrlimit)

    def apply(self, getrlimit: _GetLimit, setrlimit: _SetLimit) -> None:
        """Lower each limit to the configured value. Never raises one: an unprivileged
        process cannot exceed its current hard limit, so that is kept when lower.

        A system may refuse a limit it has a name for. That one is reported and left out, as
        all of them are on Windows; the others still hold."""
        import resource  # noqa: PLC0415 - Unix only

        for which, name, value in (
            (resource.RLIMIT_AS, b"address space", self.address_space_bytes),
            (resource.RLIMIT_NOFILE, b"open files", self.open_files),
            (resource.RLIMIT_CPU, b"processor time", self.cpu_seconds),
        ):
            _, hard = getrlimit(which)
            capped = value if hard == resource.RLIM_INFINITY else min(value, hard)
            try:
                setrlimit(which, (capped, capped))
            except (OSError, ValueError):
                # This runs between fork and exec, where logging could deadlock.
                os.write(2, b"flightdeck proxy: this system refuses the limit on " + name + _WITHOUT)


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
            # after the spawn would race with it. apply only calls get/setrlimit and write.
            preexec_fn=limits.applier(),
        )
    except OSError as exc:
        raise ToolServerError(f"cannot start tool server {command[0]!r}: {exc.strerror}") from exc
