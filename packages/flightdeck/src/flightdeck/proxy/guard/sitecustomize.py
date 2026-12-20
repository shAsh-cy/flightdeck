"""Network guard for Python tool servers started by the stdio proxy.

The proxy puts this directory first on the child's PYTHONPATH, so Python's
``site`` module imports this file at start-up. It installs an audit hook that
refuses to create AF_INET and AF_INET6 sockets, refuses to connect, bind
or send on one that already exists (for example a socket built from an
inherited file descriptor), and refuses name lookups, which would otherwise
carry data out through the resolver.

This is not an OS sandbox. Native extensions, non-Python servers, and Python
started with ``-S`` or ``-I`` (which skip sitecustomize) are not covered. It
also shadows any other ``sitecustomize`` module on the path. It exists to turn
an accidental network call in a tool server into a loud error.

Standard library only: it runs inside arbitrary tool server interpreters.
"""

from __future__ import annotations

import socket
import sys

_INET = frozenset({socket.AF_INET, socket.AF_INET6})
_USE_EVENTS = frozenset({"socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg"})
_LOOKUPS = frozenset(
    {"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex", "socket.gethostbyaddr"}
)


class NetworkBlockedError(PermissionError):
    """A tool server tried to use an internet socket."""


def block_inet(event: str, args: tuple[object, ...]) -> None:
    """Audit hook: raise for internet socket creation or use, ignore everything else."""
    if event == "socket.__new__" and args[1] in _INET:
        raise NetworkBlockedError("flightdeck proxy: tool servers may not create network sockets")
    if event in _USE_EVENTS and getattr(args[0], "family", None) in _INET:
        raise NetworkBlockedError(f"flightdeck proxy: tool servers may not use network sockets ({event})")
    if event in _LOOKUPS:
        raise NetworkBlockedError(f"flightdeck proxy: tool servers may not resolve names ({event})")


sys.addaudithook(block_inet)
