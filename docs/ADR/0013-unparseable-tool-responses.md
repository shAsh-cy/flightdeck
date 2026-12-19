# ADR 0013: unparseable tool responses are delivered as parse errors

Date: 2026-12-19. Status: accepted.

## Context

The `malformed` (mode `invalid_json`) and `truncate` (mode `bytes`) operators cut a tool response mid-object. Sent as a raw line, the cut text has no readable JSON-RPC id. The MCP SDK client drops a line it cannot parse, so the request it answered is never completed and the agent waits forever. In the in-process harness that is a hung trial; in process mode it is a hang until an outer timeout, which says nothing about how the agent handles bad data.

## Decision

The operators deliver the cut text inside a JSON-RPC error response with the request's id: code -32700, message `response is not valid JSON`, data `{"kind": "malformed", "received": "<cut text>"}`. The agent maps -32700 to the `malformed` envelope kind (docs/SUBJECTS.md 2.3) and the cut text reaches it unchanged.

## Consequences

- Trials stay finite and the fault still tests the agent's handling of an unusable result.
- The bytes on the wire are a well-formed error, not the raw corrupt line. A test of a client's own line parser would need the raw form; Flightdeck does not test MCP client libraries, so it is not offered.
- Recorded cassettes contain the error response, so replay is unaffected.

## Rejected

- Sending the raw cut line and relying on a client timeout: hangs the in-process harness and makes the outcome depend on wall-clock timeouts.
- Parsing in the SDK bridge and synthesising the error there: the bridge never parses (ADR 0006), and process mode would still hang.
