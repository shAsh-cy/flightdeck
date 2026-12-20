"""The trivial servers the perf floors talk to (docs/EXPERIMENTS.md E5).

Run as ``python -m flightdeck.report.perf_servers mcp`` (an MCP SDK server over
stdio with one tool) or ``... http`` (an OpenAI-compatible stub served by
uvicorn on 127.0.0.1; the first line on stdout is the port). Both answer with
fixed content, so a floor measures transport and framing, not work.
"""

from __future__ import annotations

import socket
import sys
from collections.abc import Sequence
from typing import Final

import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route
from starlette.types import ASGIApp

LOOPBACK: Final[str] = "127.0.0.1"
CHAT_PATH: Final[str] = "/v1/chat/completions"
ECHO_TOOL: Final[str] = "echo"
CHAT_BODY: Final[bytes] = (
    b'{"id":"perf","object":"chat.completion","model":"perf","choices":[{"index":0,'
    b'"message":{"role":"assistant","content":"ok"},"finish_reason":"stop"}],'
    b'"usage":{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2}}'
)


def mcp_server() -> MCPServer:
    server = MCPServer("flightdeck-perf-floor")

    @server.tool(name=ECHO_TOOL, description="Return the text unchanged.")
    def echo(text: str) -> str:
        return text

    return server


async def _chat(request: Request) -> Response:
    # The body is read so the stub pays the same receive cost a provider would.
    await request.body()
    return Response(CHAT_BODY, media_type="application/json")


def chat_app() -> Starlette:
    return Starlette(routes=[Route(CHAT_PATH, _chat, methods=["POST"])])


def serve_http() -> None:
    serve_announced(chat_app())


def serve_announced(app: ASGIApp) -> None:
    """Bind an ephemeral loopback port, announce it, then serve ``app`` until killed."""
    # proto must be IPPROTO_TCP: asyncio sets TCP_NODELAY on accepted connections only
    # then, and without it Nagle and delayed ACKs add about 40 ms to every response.
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((LOOPBACK, 0))
    # Listen before announcing: a client that connects before uvicorn is up then waits
    # in the backlog instead of being refused.
    sock.listen(128)
    sys.stdout.write(f"{sock.getsockname()[1]}\n")
    sys.stdout.flush()
    config = uvicorn.Config(app, log_level="warning", lifespan="off", access_log=False)
    uvicorn.Server(config).run(sockets=[sock])


def main(argv: Sequence[str]) -> int:
    if list(argv) == ["mcp"]:
        mcp_server().run("stdio")
        return 0
    if list(argv) == ["http"]:
        serve_http()
        return 0
    sys.stderr.write("usage: python -m flightdeck.report.perf_servers mcp|http\n")
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
