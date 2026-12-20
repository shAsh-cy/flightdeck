# Interceptor contract

Status: version 1. Implemented by `flightdeck-core` (Python). Any implementation in any language must pass the conformance fixtures in `contracts/fixtures/`.

This contract exists so that a sibling project, Provenance Gate (an information-flow firewall for MCP agents), can adopt Flightdeck's interceptor core later. Provenance Gate does not exist yet. Every field reserved for it is marked **RESERVED, placeholder value**.

## 1. Frames

A frame is one message on one channel.

| Field | Type | Meaning |
|---|---|---|
| `channel` | `"model"` or `"tool"` | Model API (OpenAI-compatible HTTP) or tool server (MCP). |
| `direction` | `"to_upstream"` or `"to_client"` | Agent to dependency, or back. |
| `kind` | `"request"`, `"response"`, `"notification"`, `"unknown"` | From framing alone. |
| `body` | bytes | Exactly the bytes on the wire. For MCP stdio: one line without its trailing `\n`. For MCP Streamable HTTP: the POST body, or the `data` of the event that carries the response in a `text/event-stream` answer (section 1.1). For the model channel: the HTTP body. |
| `method` | string or null | JSON-RPC `method`, or `"<VERB> <path>"` for HTTP requests. |
| `status` | integer or null | HTTP status of responses that came over HTTP: model-channel responses, and tool-channel responses over Streamable HTTP. Null for stdio and for rendered tool faults. |
| `headers` | list of `[name, value]` | Lower-case names, allow-listed: `content-type`, `retry-after`, `mcp-protocol-version`, `mcp-method`, `mcp-name`, `mcp-session-id`. Never `authorization`, cookies or API key headers. |
| `faults` | list of injected faults | Faults applied to produce this frame. Empty for frames nobody modified. |

### 1.1 MCP framing

stdio: messages are UTF-8 JSON, one per line, separated by `\n`. A line is classified without full validation:

- has `method` and `id` (not null): `request`
- has `method` and `"id": null`: `unknown` (JSON-RPC forbids a null request id, and treating it as a notification would drop its response)
- has `method` and no `id`: `notification`
- has `id` and `result` or `error`: `response`
- a JSON array (a batch, removed in 2025-06-18 and later): `unknown`
- anything else, including invalid JSON and invalid UTF-8: `unknown`

Streamable HTTP: one message per POST body, classified by the same rules. A server may answer a request with `application/json` (the body is the response) or with a `text/event-stream`; the events are read by the rules in section 4.3, and the event of type `message` whose data is the response to this request (same id) ends the answer. Earlier events are server messages for the client, not part of the response frame. The session id (`mcp-session-id`) is never put in a frame's headers: it differs on every run.

Unknown frames are forwarded unchanged and recorded. A frame that is not modified is forwarded as the same bytes (invariant I10): implementations must never decode and re-encode a frame they do not modify.

### 1.2 MCP eras

| Era | How it is recognised |
|---|---|
| `2025-11-25` (stateful) | The first client request is `initialize` with `params.protocolVersion` in the handshake set (`2024-11-05`, `2025-03-26`, `2025-06-18`, `2025-11-25`), followed by `notifications/initialized`. The session keeps that era. |
| `2026-07-28` (stateless) | No handshake. Every request carries `params._meta["io.modelcontextprotocol/protocolVersion"]`, plus `io.modelcontextprotocol/clientCapabilities` and `io.modelcontextprotocol/clientInfo`. Clients may first call `server/discover`. Over HTTP, requests carry `MCP-Protocol-Version`, `Mcp-Method`, and `Mcp-Name` on `tools/call`, `resources/read` and `prompts/get`. |

Era detection is per message for the stateless era and per session for the stateful era. A message whose `_meta` protocol version differs from the era the session already settled on is forwarded and recorded; the server, not the proxy, answers it with the version-mismatch error (`-32022`).

## 2. Context

Built once per exchange by the session that owns the trajectory.

| Field | Type | Meaning |
|---|---|---|
| `channel` | string | as above |
| `era` | string | `2025-11-25`, `2026-07-28`, or `openai-chat` for the model channel |
| `run_id` | string | |
| `task_id` | string | |
| `trial_index` | integer | |
| `step_index` | integer | zero-based, across both channels |
| `virtual_time_ms` | integer | trial virtual clock |
| `request_key` | hex string | `sha256(channel || 0x00 || canonical(normalise(redacted request)))` |
| `occurrence` | integer | earlier requests in this trajectory with the same key |
| `labels` | map of string to string | **RESERVED, placeholder value.** Taint labels for Provenance Gate. Flightdeck always passes an empty immutable map, and no Flightdeck behaviour depends on it. |

## 3. Stages and decisions

A stage implements:

```
on_request(ctx, frame) -> Decision
on_response(ctx, request, response) -> Frame
```

`Decision` is one of:

- `Forward`: continue to the next stage, and finally upstream.
- `Respond(frame)`: answer with this frame. Later stages and upstream are skipped.
- `Fail(fault)`: answer with the channel's rendering of this fault. Later stages and upstream are skipped.

### 3.1 Slots

The pipeline has named slots, in request order:

| Slot | Default occupant | Purpose |
|---|---|---|
| `redaction` | the redactor | Secrets are replaced with `<redacted:hmac8>` placeholders. See 3.3. |
| `policy` | `NoopPolicyStage` (always `Forward`) | **RESERVED, placeholder value.** Where Provenance Gate's policy engine will plug in. Its presence is tested. |
| `cassette` | cassette stage | Record, replay, or replay then live. |
| `faults` | fault stage | Seeded fault injection. |

### 3.2 Ordering guarantees

1. Request path: stages are consulted in slot order. The first `Respond` or `Fail` ends the request path.
2. Response path: `on_response` runs in reverse slot order for every stage that returned `Forward` for this request, and only those. The deciding stage and stages after it do not see the response.
3. A stage that does not change a response returns the same frame object.
4. For one trajectory, exchanges are processed in the order requests arrive. Step indexes are assigned in that order.
5. Exceptions raised by a stage end the exchange; the session decides the trial verdict (a replay divergence ends the trial as `diverged`; anything else is infrastructure and ends it as `errored`).

### 3.3 Redaction

Redaction applies to every frame that enters the pipeline from outside:

- **Requests**: stages after the `redaction` slot see the redacted request, and the request key is computed over it. Upstream receives the original bytes, so a live dependency is not affected.
- **Responses**: a response is redacted when it enters the pipeline (from upstream, from a `Respond`, or from a rendered fault), before any stage sees it. The client receives the redacted response.

The client sees the same bytes in record and in replay, because replay can only ever serve redacted bytes. If record served unredacted responses, an agent that echoes a value would send different requests in replay and diverge. A redactor is deterministic and idempotent, and returns the same object when nothing matches.

## 4. Conformance fixtures

`contracts/fixtures/*.jsonl`: one JSON object per line. Bytes are given as UTF-8 text in `*_text` fields, or base64 in `*_b64` when not valid UTF-8.

### 4.1 `framing.jsonl`

```
{"name": str, "input_text"|"input_b64": str,
 "expected": {"kind": str, "method": str|null, "id": json|null, "era_hint": str|null}}
```

`era_hint` is `2025-11-25` for `initialize`, the `_meta` protocol version when present, and null otherwise.

### 4.2 `pipeline.jsonl`

```
{"name": str,
 "request_text": str,
 "stages": [{"slot": str, "on_request": "forward" | {"respond_text": str} | {"fail": str},
             "on_response": "identity" | {"replace_text": str}}],
 "upstream_response_text": str|null,
 "expected": {"decision": "forward"|"respond"|"fail",
              "decided_by": str|null,
              "forwarded_text": str|null,
              "client_text": str|null,
              "on_response_order": [str]}}
```

`forwarded_text` is what upstream received (null if nothing was forwarded). `client_text` is the final response. For `fail`, the fixture renderer returns a JSON-RPC error `{"jsonrpc":"2.0","id":<request id>,"error":{"code":-32000,"message":"<operator>"}}` encoded compactly, and `client_text` is that.

The fixture redactor replaces the bytes `sk-test-secret` with `<redacted:fixture>` wherever they occur and returns the same frame object when they do not.

The runner in each implementation builds scripted stages from this description, runs the pipeline and compares every expected field.

### 4.3 `sse.jsonl`

```
{"name": str, "stream_text"|"stream_b64": str,
 "expected": [{"event": str, "data_text": str}]}
```

`expected` lists, in order, the events a decoder dispatches for the whole stream, each with its type (`message` when no `event` field was given) and its data. The rules are the WHATWG event stream rules: lines end with CRLF, LF or CR; a leading UTF-8 byte order mark is dropped; a line starting with `:` is a comment; a field without `:` has an empty value; one space after the `:` is removed; `data` values are joined with LF; a blank line dispatches the event when at least one `data` field was seen; an event not ended by a blank line at the end of the stream is discarded; `retry` and unknown fields are ignored. The data is kept as bytes, never decoded. The runner feeds each stream whole, in 3-byte chunks and byte by byte.
