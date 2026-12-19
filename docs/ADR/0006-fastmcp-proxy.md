# ADR 0006: Intercept MCP frames as bytes, not through an SDK proxy

Status: accepted, 2026-12-19.

## Context

Flightdeck sits between an agent and its MCP tool servers. It must record what was on the wire, replay it exactly, and forward unmodified frames byte for byte (invariant I10). An existing proxy would save work: the standalone FastMCP project documents one (`FastMCP.as_proxy`), and the MCP Python SDK 1.x shipped FastMCP as `mcp.server.fastmcp`. The standalone project is not installed here, so its proxy was not run; the analysis below applies to any proxy that works on SDK message objects.

What was checked in this repository (mcp 2.4.0, mcp-types 2.4.0, pydantic 2.14.4, Python 3.13.18):

- `mcp.server.fastmcp` exists only as a stub that raises `ModuleNotFoundError` pointing at `mcp.server.mcpserver.MCPServer`. `MCPServer` has no proxy constructor and nothing in the installed `mcp` or `mcp_types` packages forwards to another server. The standalone `fastmcp` package is not installed and not a dependency.
- Any proxy built on the SDK decodes each message into pydantic models (`mcp_types.jsonrpc_message_adapter`) and serialises it again with `model_dump_json(by_alias=True, exclude_unset=True)`, as the SDK stdio transports do. `packages/core/tests/test_adr_0006_sdk_reencoding.py` shows that this round trip changes the bytes: envelope keys are reordered, whitespace is removed, string escapes such as `\u00e9` are rewritten as UTF-8, and a request with the id `1.0` loses its id and becomes a notification. Typed results also gain defaults when serialised, for example `"resultType":"complete"` on a `CallToolResult` that never carried it.
- An SDK-level proxy also bridges eras: it negotiates its own session with the server, so the client's `initialize` or `_meta` envelope is not what the server receives.

## Decision

Flightdeck intercepts frames, not SDK objects. `flightdeck-core` reads one message per line as bytes, classifies it with a single minimal decode (`framing.classify`), and forwards the original bytes object unless a stage replaces the frame. Responses are matched to requests by JSON-RPC id without re-encoding (`proxy.TransportUpstream`).

The SDK is still used where it is the subject rather than the transport: `flightdeck_core.sdk_bridge` runs SDK clients and servers over core byte transports for in-process tests and the harness. `sdk_bridge.serve` mirrors the reader and writer loops of `mcp.server.stdio.stdio_server` instead of passing `anyio.AsyncFile` objects over pipe descriptors to `stdio_server`, because AsyncFile performs every line read and write in a worker thread. The SDK serialises what it sends either way, so the bridge produces the same bytes as real stdio; a slow test compares the two for the same input. The per-call cost of both options is printed by `uv run python packages/core/benchmarks/bench_framing.py`.

## Consequences

- What is recorded is what was on the wire, in both eras, including frames the SDK would reject or rewrite.
- Flightdeck owns its framing code and the conformance fixtures in `contracts/fixtures/`, rather than inheriting fixes from the SDK.
- `sdk_bridge` imports private SDK names (`mcp.client.stdio._parse_line`, `mcp.server._malformed`, `mcp.shared._context_streams`, `MCPServer._lowlevel_server`) so that it runs the same code as the SDK stdio path. An SDK upgrade must re-run `packages/core/tests/test_sdk_bridge.py` and this record's test, which pins the versions above.
