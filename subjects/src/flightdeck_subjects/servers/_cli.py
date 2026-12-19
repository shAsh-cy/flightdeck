"""Command line entry shared by the tool servers: ``--state PATH``, served over stdio."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from pathlib import Path

from mcp.server.mcpserver import MCPServer


def serve_stdio(build: Callable[[Path], MCPServer], argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Serve a subject tool server over stdio.")
    parser.add_argument("--state", type=Path, required=True, help="SQLite state file")
    args = parser.parse_args(argv)
    build(args.state).run("stdio")
