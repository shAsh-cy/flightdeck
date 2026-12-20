"""ASGI middleware that answers only callers on this machine, and the ASGI types it needs.

Every Flightdeck HTTP listener binds 127.0.0.1, but a web page in the user's
browser can still reach loopback: through a DNS name rebound to 127.0.0.1 (the
Host header then names the page's domain), or with a cross-origin request (the
browser then sends an Origin header). Agents, MCP SDK clients and the proxy send
neither, so both are refused.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, MutableMapping
from typing import Any, Final

__all__ = [
    "LOOPBACK_HOSTS",
    "AsgiApp",
    "LocalCallersOnly",
    "Receive",
    "Scope",
    "Send",
    "header_pairs",
    "host_name",
    "is_local_caller",
]

# ASGI messages are dictionaries of mixed values by specification; Any matches the
# types servers and frameworks use, so these aliases interoperate with them.
type Scope = MutableMapping[str, Any]
type Message = MutableMapping[str, Any]
type Receive = Callable[[], Awaitable[Message]]
type Send = Callable[[Message], Awaitable[None]]
type AsgiApp = Callable[[Scope, Receive, Send], Awaitable[None]]

LOOPBACK_HOSTS: Final = frozenset({"127.0.0.1", "localhost", "[::1]"})
"""Host header names (without port) that mean this machine."""


def header_pairs(scope: Scope) -> list[tuple[str, str]]:
    """The request headers as (lower-case name, value) strings, in order."""
    raw: Iterable[tuple[bytes, bytes]] = scope.get("headers", ())
    return [(name.decode("latin-1").lower(), value.decode("latin-1")) for name, value in raw]


def host_name(header: str) -> str:
    """The name in a Host header without its port: ``[::1]:80`` -> ``[::1]``."""
    if header.startswith("["):
        return header.split("]", 1)[0] + "]"
    return header.rsplit(":", 1)[0]


def is_local_caller(headers: Iterable[tuple[str, str]], allowed_hosts: frozenset[str]) -> bool:
    """True when the first Host header is an allowed name and there is no Origin header."""
    host: str | None = None
    for name, value in headers:
        if name == "origin":
            return False
        if name == "host" and host is None:
            host = value
    return host_name(host or "") in allowed_hosts


class LocalCallersOnly:
    """Passes HTTP requests from local callers to ``app``; answers the rest with ``refusal``.

    ``refusal`` is an ASGI app so each listener can refuse in its own protocol's
    error shape. Non-HTTP scopes (lifespan) pass through.
    """

    __slots__ = ("_allowed", "_app", "_refusal")

    def __init__(self, app: AsgiApp, *, allowed_hosts: frozenset[str], refusal: AsgiApp) -> None:
        self._app = app
        self._allowed = allowed_hosts
        self._refusal = refusal

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not is_local_caller(header_pairs(scope), self._allowed):
            await self._refusal(scope, receive, send)
            return
        await self._app(scope, receive, send)
