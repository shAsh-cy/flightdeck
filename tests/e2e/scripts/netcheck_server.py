"""A minimal MCP stdio tool server (standard library only) whose one tool tries to
reach the network, for the proxy's network guard test.

``fetch`` tries to open a TCP connection to 192.0.2.1:80 (TEST-NET-1, never
routed). It reports how far it got: ``socket`` if creating the socket raised,
``connect`` if connecting raised, ``connected`` otherwise. ``environment`` lists
the environment variable names the server was started with.
"""

from __future__ import annotations

import json
import os
import socket
import sys

TARGET = ("192.0.2.1", 80)


def fetch() -> tuple[bool, str]:
    stage = "socket"
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        stage = "connect"
        with sock:
            sock.settimeout(2)
            sock.connect(TARGET)
    except OSError as exc:
        return True, f"{stage}: {type(exc).__name__}: {exc}"
    return False, "connected"


def call(name: str) -> dict[str, object]:
    if name == "fetch":
        failed, text = fetch()
    else:
        failed, text = False, json.dumps(sorted(os.environ))
    return {"content": [{"type": "text", "text": text}], "isError": failed}


def answer(message: dict[str, object]) -> dict[str, object] | None:
    method, params = message.get("method"), message.get("params") or {}
    if "id" not in message:
        return None
    if method == "initialize":
        result: dict[str, object] = {
            "protocolVersion": "2025-11-25",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "netcheck", "version": "1"},
        }
    elif method == "tools/call" and isinstance(params, dict):
        result = call(str(params.get("name")))
    else:
        return {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32601, "message": "no method"}}
    return {"jsonrpc": "2.0", "id": message["id"], "result": result}


def main() -> None:
    for line in sys.stdin:
        reply = answer(json.loads(line))
        if reply is not None:
            sys.stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
