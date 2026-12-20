"""Repository-wide pytest configuration.

Installs a Python audit hook that fails any test which opens a non-loopback
network connection or resolves a non-local host name. Tests never need the
network; this makes that a property rather than a habit. The hook covers this
process only: processes a test starts (the e2e suite) run real Flightdeck code on
loopback, and tool servers have their own guard (flightdeck/proxy/guard).
"""

from __future__ import annotations

import ipaddress
import socket
import sys
from typing import Final

LOCAL_NAMES: Final = frozenset({"localhost", "127.0.0.1", "::1", "", None, "testserver", "flightdeck.local"})


_LOOKUPS: Final = frozenset(
    {"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex", "socket.gethostbyaddr"}
)
"""Every name or address lookup the socket module audits."""


class NetworkBlockedError(RuntimeError):
    """Raised inside the audit hook when a test tries to reach the network."""


def _is_loopback(host: object) -> bool:
    if host in LOCAL_NAMES:
        return True
    try:
        return ipaddress.ip_address(str(host)).is_loopback
    except ValueError:
        return False


def _guard(event: str, args: tuple[object, ...]) -> None:
    if event in {"socket.connect", "socket.sendto", "socket.sendmsg"}:
        sock, address = args[0], args[-1]
        if getattr(sock, "family", None) == socket.AF_UNIX:
            return
        host = address[0] if isinstance(address, tuple) and address else address
        if not _is_loopback(host):
            raise NetworkBlockedError(f"test tried to reach the network: {event} {address!r}")
    elif event in _LOOKUPS and not _is_loopback(args[0]):
        raise NetworkBlockedError(f"test tried to resolve a non-local name: {args[0]!r}")


def pytest_configure() -> None:
    sys.addaudithook(_guard)
