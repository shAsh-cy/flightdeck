"""A small MCPServer used by the SDK bridge tests, in process and as a stdio subprocess."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer


def build_server() -> MCPServer:
    server = MCPServer("flightdeck-demo")

    @server.tool()
    def add(a: int, b: int) -> int:
        """Add two integers."""
        return a + b

    @server.tool()
    def shout(text: str) -> str:
        """Upper-case a string."""
        return text.upper()

    return server


if __name__ == "__main__":
    build_server().run()
