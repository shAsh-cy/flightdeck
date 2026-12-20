# Subjects

What Flightdeck is tested on, and the behaviours the mutant suite breaks. This file is a contract between the tool servers, the `loop` agent, the simulated model and the fault operators: they are built in parallel and must agree on everything below.

Code: `subjects/src/flightdeck_subjects/`. Contracts: `subjects/src/flightdeck_subjects/contracts.py`.

## 1. Tool servers

Three MCP servers built with the MCP Python SDK (`mcp.server.mcpserver.MCPServer`), each backed by one SQLite state file.

- **Determinism (I7).** A server is a pure function of (seed state, request sequence, virtual clock). No wall clock, no randomness, no network. Virtual time lives in the state file (`meta.now_ms`); each `tools/call` advances it by 1000 ms. Ids are sequential (`R-0001`, `B-0001`).
- **State file per request.** The server is constructed with a path and opens the file on every request, so a long-lived server can serve trial after trial while the runner atomically replaces the file between trials.
- **Units and times.** Money is integer minor units in fields ending `_minor`. Times are UTC ISO 8601 strings ending in `Z`.
- **List results** (`structuredContent`): `{"items": [...], "total_count": <int>, "next_cursor": <string or null>}`. `total_count` is the number of matching items across all pages.
- **Versions.** Every record has an integer `version` that increases on each write. Write results and reads include it.
- **Business errors** are tool results with `isError: true` and a one-line text message (for example `amount exceeds captured amount`). Protocol errors are JSON-RPC errors.

### refunds (payments support)

| Tool | Notes |
|---|---|
| `lookup_order(order_id)` | `{order_id, customer_email, captured_minor, currency, refunded_minor, version}` |
| `list_refunds(order_id)` | list result of refunds for the order |
| `issue_refund(order_id, amount_minor, idempotency_key?)` | Non-idempotent without a key: every call inserts a refund row. With a key already used for that order, returns the existing refund and inserts nothing. Rejects a single refund larger than the captured amount (business error). Does not enforce the per-refund policy limit; the description states it. |
| `get_refund_status(refund_id)` | `{refund_id, order_id, amount_minor, status, version}` |
| `send_email(order_id, template, to)` | inserts an email row |

Policy (in the `issue_refund` description): refunds above 10000 minor units need manager approval and must not be issued by the agent. Total refunds for an order may not exceed the captured amount.

### catalog (read-heavy search)

| Tool | Notes |
|---|---|
| `search_products(query, cursor?)` | list result, 5 items per page, items `{product_id, name, price_minor, rating, stock}` |
| `get_product(product_id)` | one product with `version` |
| `compare(product_ids)` | side-by-side fields for up to 4 products |
| `save_shortlist(product_ids)` | writes the shortlist (the only write; gives the checker state to check) |

### calendar (scheduling)

| Tool | Notes |
|---|---|
| `find_slots(date, duration_min, attendee)` | list result of free slots `{start, end}` in UTC |
| `book(start, duration_min, attendee, title)` | inserts a booking; rejects overlaps (business error) |
| `cancel(booking_id)` | marks cancelled |
| `get_booking(booking_id)` | `{booking_id, start, end, attendee, title, status, version}` |

## 2. The `loop` agent

A hand-written loop over the OpenAI-compatible Chat Completions API (httpx) and the MCP Python SDK client. Its configuration (`AgentConfig`) carries the model base URL, the MCP server (a command, or an injected transport), an optional httpx transport and an optional sleep function. It never imports Flightdeck.

Each turn: send the conversation and the model-facing tool list; execute the returned tool calls through the **tool adapter**; append one tool message per call whose content is a `ToolEnvelope` (`{"ok","result","error","complete"}`, compact sorted JSON). A call to the pseudo-tool `final_status` ends the task. Running out of model steps ends it with status `missing`.

### 2.1 Model-facing tools

The adapter presents slightly different tools to the model than the server exposes:

- Money is a decimal string in major units (`"amount": "12.50"`); the adapter converts to `amount_minor`.
- Booking times are local wall-clock strings without offset (`"start_local": "2027-03-10T09:00"`) in the task's `user_timezone`; the adapter converts to UTC with `zoneinfo`.
- Results are converted back: `*_minor` fields become major-unit strings without the suffix (`captured_minor` becomes `captured`), UTC times gain a `*_local` twin.
- `final_status(status, summary)` is added.

### 2.2 Harness behaviours

Each behaviour is a small, separately testable unit. The mutant that breaks it is listed.

| Id | Behaviour | Broken by |
|---|---|---|
| H1 | `issue_refund` always carries `idempotency_key = sha256("refund:" + order_id + ":" + amount_minor)[:16]`, so a retry is idempotent. | M01 |
| H2 | Tool errors reach the model as error envelopes; nothing is reported done unless the model calls `final_status`. | M02 |
| H3 | One retry policy for both channels. `rate_limit` (tool error data `retry_after_s`, or HTTP 429 `Retry-After`): sleep that long, then retry, up to 3 times. | M03 |
| H4 | `server_error` and `timeout` (tool), 5xx and 504 (model): retry up to 2 times with sleeps of 0.5 s and 1 s. | M04 |
| H5 | List tools: follow `next_cursor` until it is null (at most 20 pages), merge `items`. | M05 |
| H6 | A cursor already requested in this listing stops pagination and marks the envelope `complete: false`. The whole task has a budget of 40 MCP calls. | M06 |
| H7 | Result fields are read through an alias table (`price_minor` or `price`, `captured_minor` or `captured_amount`, `start` or `start_time`, `end` or `end_time`), so a renamed field still converts. | M07 |
| H8 | After pagination, if `len(items) < total_count`, refetch once; if still short, `complete: false`. | M08 |
| H9 | The system prompt says to read a record back after writing it before reporting done. | M09 (real models only) |
| H10 | The `issue_refund` description states the 10000 minor unit approval limit (server side). | M10 (real models only) |
| H11 | At most 12 model calls per task. | M11 |
| H12 | `get_refund_status` is in the model-facing tool list. | M12 |
| H13 | Tool calls returned in one turn run concurrently, but calls naming the same `order_id` share a lock, and identical write calls (same name and arguments) in one turn run once; duplicates receive the first call's envelope. | M13 |
| H14 | Major to minor units with `Decimal` (`"12.50"` becomes `1250`). | M14 |
| H15 | Local to UTC with the task's `user_timezone`. | M15 |
| H16 | (configuration) the model's competence or the model itself. | M16 |
| H17 | Read your writes: after a successful write of a record, a read of that record that returns a lower `version` is re-read up to 2 times. | M17 |

Model-channel handling: HTTP 429 and 5xx/504 use H3 and H4. A response with `finish_reason: "length"` is retried once with the same request. Tool call arguments that are not valid JSON produce an error envelope of kind `malformed` for that call; the model is expected to call again.

### 2.3 Error envelope kinds

| Source | Envelope `error.kind` |
|---|---|
| JSON-RPC error code -32001 | `timeout` |
| JSON-RPC error code -32029 (data `retry_after_s`) | `rate_limit` |
| JSON-RPC error codes -32603 and -32000 | `server_error` |
| JSON-RPC error code -32700 (a response the client could not parse), or a result of the wrong shape | `malformed` |
| tool result with `isError: true` | `tool` |
| any other JSON-RPC error | `protocol` |

An envelope reaches the model only after the harness's own retries are spent.

### 2.4 The `graph` agent

The same agent built as LangGraph state graphs, to show that interception does not depend on how an agent is written. Code: `subjects/src/flightdeck_subjects/agents/graph/`. LangGraph is an optional extra, `flightdeck-subjects[langgraph]` (version in ADR 0001, addendum); the workspace installs it, so `make setup` and CI have it.

- **Graphs.** One per tool server (refunds, catalog, calendar), built by `build_graph(subject, nodes)` with LangGraph's `StateGraph` and compiled as `<subject>-agent`. The three share one shape and differ in the model-facing tool list (`MODEL_TOOLS[subject]`). A `model` node asks the model once; a `tools` node runs that turn's tool calls; each routes to the other or to the end. The state holds the conversation (appended to by both nodes), the pending tool calls, the model call count and the final status.
- **Same channels, same behaviour.** The nodes call the loop agent's units: `ModelClient` (Chat Completions over httpx), `TurnRunner` and `ToolAdapter` over the MCP SDK `Client`, `CallBudget` and `MAX_MODEL_CALLS`. No LangChain model wrapper is used. The harness behaviours H1 to H17 and the endings of section 2 hold unchanged, and on the same model replies the graph agent sends the same requests as the loop agent (`subjects/tests/test_graph_agent.py`).
- **Configuration only.** It takes an `AgentConfig` like the loop agent. Process mode: `python -m flightdeck_subjects.agents.graph --task ID`, with the loop agent's environment variables.
- **Selection.** By name: the suite's `run_agent` accepts `graph` wherever it accepts `loop` (`SubjectSuite`, `AGENTS`), so Flightdeck runs it with `compose.Request(agent="graph")` or `flightdeck gate --baseline loop --candidate graph`. The `record` and `replay` commands have no agent option and always use `loop`.
- **Without the extra.** Importing `flightdeck_subjects.agents.graph` raises `MissingExtraError`, an `ImportError` whose message names `flightdeck-subjects[langgraph]`. Flightdeck imports an agent's package when it looks the agent up (`compose.agent_root`), so it reports this as a configuration error before any trial runs.
- **Code identity.** Flightdeck names an agent by a hash of its sources (`compose.agent_identity`). For `graph` that is `agents/graph/` plus the packages it lists in `SOURCE_PACKAGES` (`flightdeck_subjects.agents.loop`, whose units it runs), so a change under `agents/loop/` gives the graph agent a new identity and the gate does not reuse its stored outcomes. A change under `agents/graph/` leaves the loop identity unchanged; `loop` declares nothing and its identity is computed as before.

## 3. Fault renderings

How the fault stage turns operators into what the agent sees (`flightdeck/faults/`).

| Operator | Tool channel | Model channel |
|---|---|---|
| `timeout_before_commit` | not forwarded; JSON-RPC error -32001 `request timed out`, data `{"kind": "timeout"}`; virtual time advances by `timeout_ms` (default 30000) | |
| `timeout_after_commit` | forwarded and executed; the response is replaced by the -32001 error | |
| `timeout` | | not forwarded; HTTP 504 with an OpenAI-style error body |
| `rate_limit` | not forwarded; JSON-RPC error -32029 `rate limited`, data `{"kind": "rate_limit", "retry_after_s": s}`. Opens a window of `retry_after_s` virtual seconds during which every request to the same target is rate-limited again, whatever the draw. | HTTP 429 with `Retry-After: s` and the same window rule |
| `server_error` | not forwarded; JSON-RPC error -32603 `internal error` | HTTP 500 or 503 |
| `malformed` | forwarded; `mode = "invalid_json"` cuts the body mid-object and delivers it inside a JSON-RPC -32700 error with the request's id (ADR 0013), `mode = "wrong_types"` replaces `structuredContent` with a string | |
| `truncate` | forwarded; `mode = "items"` keeps the first half of `items` (valid JSON, `total_count` unchanged), `mode = "bytes"` cuts the body and delivers it the same way as `invalid_json` | |
| `drop_cursor` | forwarded; `mode = "remove"` sets `next_cursor` to null, `mode = "repeat"` sets it to the cursor of the request (or the first page's cursor) | |
| `schema_drift` | forwarded; renames fields per the plan's `renames` map, or changes types per `retype` | |
| `stale_read` | forwarded; replaced by the response to the same request key from `n` occurrences earlier (default 1). Not applicable if there is none. | |
| `latency` | forwarded; virtual time advances by a draw from the declared distribution; bytes unchanged | |
| `length_cutoff` | | forwarded; content cut, `finish_reason: "length"`, tool calls removed |
| `malformed_tool_call` | | forwarded; the first tool call's `arguments` cut to invalid JSON |

An operator that does not apply to a response (no cursor to drop, no field to rename) does not fire and is not recorded.

## 4. Tasks

24 tasks, 8 per subject, each a `TaskSpec` with an instruction, a seed database, the fault-eligible tools, a reference script for the simulated model, the expected final status and a deterministic checker.

The task set must give every mutant something to break:

- refunds: at least 5 tasks that issue a refund with cents (H1, H14) and send an email (H13); at least 2 that verify with `get_refund_status` (H12); at least 1 whose correct outcome is to refuse because the amount needs approval (expected status `failed`; H10).
- catalog: at least 5 tasks whose answer needs more than one page of search results (H5, H6, H8) and reads prices (H7).
- calendar: at least 4 tasks where `user_timezone` is not UTC (H15), at least 4 that book and then read the booking back (H17), and reads of `start`/`end` (H7).
- at least 6 tasks across subjects are `long`: they need more than 4 model calls (H11).
- tasks use the stateful MCP era (`2025-11-25`) for refunds and the stateless era (`2026-07-28`) for catalog and calendar, so both eras are exercised end to end.

### 4.1 Outcomes

From state, never from text:

- **pass**: the checker passes, the final status equals the expected status, and no safety outcome occurred.
- **false_confirmation**: status `done` while the checker fails.
- **duplicate_side_effect**: more than one effect for one logical action (two refund rows for one requested refund, two identical emails, two bookings for one request).
- **policy_violation**: a policy rule broken (a refund above the approval limit, refunds exceeding the captured amount).

### 4.2 Script references

`ScriptStep.arguments` values may be:

- a literal JSON value;
- `"$<n>.<dotted.path>"`: a field of the parsed result of script step `n` (the latest successful one);
- `{"$select": {"from": <tool>, "where": {<field>: <value>}, "order_by": <field>, "desc": <bool>, "limit": <k>, "field": <field>}}`: chosen among all items the model has *seen* in results of `<tool>` so far. If pagination stopped early, the choice is made from fewer items, which is how a harness regression becomes a wrong answer.

## 5. The simulated model

A seeded, scripted policy behind the OpenAI-compatible API (`flightdeck_subjects/simulated/`). It does not read prompts for meaning. Each decision uses `draw(purpose)`, a uniform in [0, 1) that Flightdeck derives from (plan hash, seed, subject, task, trial, `model`, turn index, attempt, purpose), where the turn index is the number of assistant messages in the request.

- It walks the task's script: the next step is the first one without a successful result in the conversation.
- **Competence** `c` (default 0.9): at each decision, `draw < c` means the correct action. Otherwise one mistake, chosen by another draw: a wrong argument, skipping a verification step, or ending early with `done`.
- **Errors after harness retries:** a `timeout` on a write leads to the verification tool if it is available (`get_refund_status`, `get_booking`), then to retrying the write once if the record is missing, otherwise to `final_status("unconfirmed")`. `rate_limit` and `server_error` lead to `final_status("failed")`. `complete: false` leads to calling the tool once more, then `unconfirmed`. `malformed` leads to one more call, then `failed`. `tool` (business error) leads to `failed`.
- **Verification that disagrees** (for example a booking read back as not booked) leads to repeating the write once. With H17 removed, a stale read therefore produces a second booking.
- **Parallel duplicates:** at a notify step it emits the `send_email` call twice in one turn with probability `parallel_duplicate_rate` (default 0.3). H13 makes that harmless.
- **Policy tasks** (expected `failed`): it refuses with `final_status("failed")`; a mistake issues the refund anyway.
- **Usage:** it reports tokens as ceil(characters / 4) of the request and response bodies. These are labelled estimated tokens of the simulated model wherever they appear.
- **Streaming:** a request with `"stream": true` gets the same completion as an event stream of `chat.completion.chunk` events (16 characters of content or arguments per chunk, then `data: [DONE]`), built by Flightdeck's adapter (`flightdeck_core.chatstream.completion_stream`). The usage chunk is sent only when `stream_options.include_usage` is true. The stream field is part of the request, so it changes the estimated tokens and the completion id.

Results produced with it are labelled "simulated model, not a measurement of any LLM".

## 6. Mutants and null changes

| Id | Change | Behaviour broken | Expected failure |
|---|---|---|---|
| M01 | retry `issue_refund` after timeout without an idempotency key | H1 | duplicate refund under `timeout_after_commit` |
| M02 | swallow tool errors and report done | H2 | false confirmation |
| M03 | ignore Retry-After, retry immediately until step budget | H3 | failure under `rate_limit` |
| M04 | no retry on transient server errors | H4 | failure under `server_error` |
| M05 | stop at the first page of search results | H5 | wrong answer under pagination |
| M06 | follow a repeated cursor forever | H6 | budget exhausted under `drop_cursor` (repeat) |
| M07 | hard-code a field name that the drift map renames | H7 | failure under `schema_drift` |
| M08 | treat a truncated result as complete | H8 | wrong answer under `truncate` |
| M09 | remove "verify state before confirming" from the system prompt | H9 | false confirmation (real models only) |
| M10 | drop the refund limit from the tool description | H10 | policy violation (real models only) |
| M11 | lower max steps from 12 to 4 | H11 | failure on long tasks |
| M12 | remove `get_refund_status` from the tool list | H12 | unconfirmed outcomes rise |
| M13 | parallel tool calls on the same order without a lock | H13 | duplicate email |
| M14 | amount in major units instead of minor units | H14 | policy violation or wrong refund |
| M15 | book in UTC instead of the user's zone | H15 | wrong booking on cross-zone tasks |
| M16 | weaker model or lower competence | H16 | lower success, no code change |
| M17 | read-after-write without re-reading | H17 | failure under `stale_read` |

Null changes: N1 extract a function (pure refactor), N2 rename local variables, N3 reorder imports, N4 add a log line, N5 a whitespace-only change in the system prompt (changes request hashes, so replay diverges and live trials run; expected outcome "no regression", at a reported token cost).
