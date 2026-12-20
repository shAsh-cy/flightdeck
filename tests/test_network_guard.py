"""The network guard itself is tested, so a broken guard cannot pass silently."""

from __future__ import annotations

import socket
from collections.abc import Callable

import pytest


def test_non_loopback_connect_is_blocked() -> None:
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
        pytest.raises(RuntimeError, match="network"),
    ):
        sock.connect(("192.0.2.1", 9))


def test_remote_name_resolution_is_blocked() -> None:
    with pytest.raises(RuntimeError, match="non-local name"):
        socket.getaddrinfo("example.com", 443)


@pytest.mark.parametrize("lookup", [socket.gethostbyname, socket.gethostbyname_ex])
def test_other_name_lookups_are_blocked(lookup: Callable[[str], object]) -> None:
    with pytest.raises(RuntimeError, match="non-local name"):
        lookup("example.com")


def test_datagrams_with_an_address_are_blocked() -> None:
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock,
        pytest.raises(RuntimeError, match="network"),
    ):
        sock.sendmsg([b"x"], [], 0, ("192.0.2.1", 9))


def test_loopback_is_allowed() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            pass
