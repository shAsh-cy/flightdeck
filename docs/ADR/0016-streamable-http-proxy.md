# ADR 0016: the tool-channel proxy over MCP Streamable HTTP

Date: 2026-12-20. Status: accepted.

## Context

Until now the proxy only wrapped stdio servers (`flightdeck proxy -- <command>`). Many MCP servers are reached by URL over Streamable HTTP instead. Over HTTP a message is no longer a line: a POST body carries one JSON-RPC message, the server answers a request with `application/json` or with a `text/event-stream` whose events may include server notifications and server requests before the response, a notification is answered `202 Accepted`, the stateful era (2025-11-25) adds an `Mcp-Session-Id` issued on `initialize`, and the stateless era (2026-07-28) adds the `MCP-Protocol-Version`, `Mcp-Method` and `Mcp-Name` headers (and `Mcp-Param-*` for some methods) that the server checks against the body.

The same pipeline stages (redaction, policy, cassette, faults) must run on these frames as on stdio frames, strict replay must need no upstream, and the recorded bytes must be the bytes on the wire (I10).

## Decision

**A frame is one JSON-RPC message.** The request frame's body is the POST body. The response frame's body is the response body, or, when the server answered with an event stream, the `data` of the event that carries the response (its `data:` lines joined with LF, kept as bytes, never decoded and re-encoded). Nothing HTTP-only enters the frame except what the interceptor allow-list already names: request frames carry `content-type`, `mcp-protocol-version`, `mcp-method` and `mcp-name`; response frames carry the upstream's `content-type` and its HTTP `status`. `Frame.status` was documented as model-channel only; it now also holds the status of tool-channel responses that came over HTTP, so a version-mismatch error answered with HTTP 400 is replayed with 400.

**HTTP-only state travels beside the frame, not in it.** The listener (`flightdeck_core.http_listener`) enters an `HttpCall` for each POST in a `CallScope` (a `ContextVar`) and runs the exchange; the upstream (`flightdeck.proxy.http_upstream`) reads it. The call holds the client's routing headers to forward unchanged (`MCP-Protocol-Version`, `Mcp-Method`, `Mcp-Name`, `Mcp-Param-*`), the session, the stream for server messages, and the upstream's own answer to a message that has no JSON-RPC response. The `Upstream` protocol stays `forward(ctx, request)`, so the pipeline, the cassette and the fault stage are the stdio ones, unchanged.

**Sessions are the proxy's own.** In the stateful era the proxy issues its own `Mcp-Session-Id` on `initialize` (a random credential from `secrets`; it is never recorded, so it needs no seed), requires it on later requests (400 when absent, 404 when unknown) and ends it on DELETE. The upstream's session id is learned from its answer to `initialize`, kept on the session and sent only upstream. The client therefore sees the same session behaviour in record and in replay, where no upstream exists. Neither id is recorded: `mcp-session-id` is removed from frame headers, because it differs on every run and would make a replayed trajectory differ from its recording. Requests whose `MCP-Protocol-Version` is not a handshake version belong to the stateless era and have no session, as in the MCP SDK's server.

**One proxy process is one trajectory.** It joins the trajectory named by `--token`, like the stdio proxy. Every session a client opens through it, and every stateless request, adds steps to that trajectory in arrival order, with the step tickets from the gateway's coordinator. The era in each step's context comes from the task, as on stdio.

**Response format follows the recording.** A response frame whose `content-type` is `text/event-stream` is sent to the client as one event; otherwise it is sent as `application/json` with its recorded status. If a server message arrives before the response (a progress notification, a sampling request), the proxy starts an event stream at once, sends each message as an event and ends the stream with the response. Server messages are forwarded unchanged and not recorded, as on stdio. Rendered faults carry no content type and are sent as JSON. The proxy requires the spec's `Accept: application/json, text/event-stream` (406 otherwise) and `Content-Type: application/json` (415 otherwise) itself, so a request refused in record is refused in replay.

**Infrastructure is told apart from answers.** A connection failure, an HTTP 5xx, an HTTP 429 and an event stream that ends before the response are infrastructure: `ToolServerError`, reported to the gateway so the trial is `errored` (I5), and answered to the client with HTTP 502 and a JSON-RPC error. Any other answer, including HTTP 4xx with a JSON-RPC error body, is the server's answer: recorded and delivered.

**Unsupported, and said so.** There is no standalone GET event stream: GET is answered 405 with `Allow: POST, DELETE`, which SDK clients treat as "the server offers none", and the proxy never opens one upstream, so server messages sent outside a request are not relayed. Resumption (`Last-Event-ID`, replaying missed events) is not supported. Event types other than `message` are skipped. `Authorization` and cookies are not forwarded, so servers that require authentication cannot be fronted. The deprecated HTTP+SSE transport is out of scope.

**Where the code lives.** Transport code a future interceptor needs is in `flightdeck-core`, which depends only on msgspec: the event stream decoder and encoder (`sse.py`, with conformance fixtures in `contracts/fixtures/sse.jsonl`), the header and session rules and the call scope (`streamable_http.py`), the plain-ASGI listener (`http_listener.py`) and the local-callers guard (`local_callers.py`). The httpx upstream, the hub join and the CLI wiring are in `flightdeck`. The guard moved out of the gateway so the gateway and the proxy listener share one implementation: Host must be a loopback name and any Origin header is refused, each listener with its own refusal body.

## Consequences

- Record then strict replay round-trips byte for byte over HTTP in both eras, with the subject's own MCP SDK server and the SDK's Streamable HTTP client (`packages/flightdeck/tests/runner/test_http_process.py`).
- The HTTP proxy does not exit when the agent finishes, because HTTP has no hang-up: it serves until interrupted. Steps reach the spool as they happen, so the gateway can finish the trajectory while the proxy still runs.
- An upstream's answer to a notification or an unknown message is relayed in record and not recorded, so in replay those are answered `202`; on stdio such answers are unmatched server messages, likewise absent in replay.
- Messages the client sends after a server request (its response) are POSTed like any other message and recorded as non-request steps.

## Rejected

- Putting the HTTP headers into the frame body or adding frame fields for the session: changes the bytes, or the contract, for a value that differs on every run.
- Passing the client's session id through to the upstream: replay would then hand out ids no server issued, and a second run against a restarted server would fail on a stale id.
- Mirroring the upstream's session id to the client: impossible in replay.
- Always answering with an event stream: simpler, but a client would see a different format from the one the server chose, and JSON answers with a 4xx status could not be reproduced.
- Looking up the call by frame identity in the upstream: relies on every stage passing the request object on unchanged, which the contract promises for bytes, not for frame objects.
