# Faults

How Flightdeck injects faults: plan format, schedule, persistence, and every operator on both channels. Code: `packages/flightdeck/src/flightdeck/faults/`. Plans: `faultplans/`. The plan structs are in `flightdeck/contracts/faultplan.py` and `schemas/fault-plan.schema.json`; what the agent sees for each operator is fixed by `docs/SUBJECTS.md` section 3.

## 1. Plans

A plan is a TOML file of at most 64 KiB:

```toml
id = "tool-drop_cursor-30"
description = "..."

[[rules]]
channel = "tool"            # "tool" or "model"
operator = "drop_cursor"    # must belong to the channel
probability = 0.16334       # in [0, 1]
target = "*"                # a tool name, a model id, or "*" (default)
persistence = "transient"   # transient (default), intermittent, permanent
period = 2                  # intermittent only (default 2)
params = { mode = "remove" }
```

`load_plan(path)` returns `LoadedPlan(plan, plan_hash)`. Loading fails with `InputLimitError` if the file is over 64 KiB, and with `ConfigError` if it is not UTF-8 TOML, does not match the structs, names an operator that does not belong to the rule's channel, or has a parameter that is unknown, of the wrong type or out of range. `plan_hash` is the sha256 of the canonical JSON of the plan with defaults filled in, so formatting changes do not change it.

## 2. Schedule

`SeededSchedule(plan, plan_hash, seed=, subject=, task=, trial=)` decides, for one request, which fault (if any) applies:

- Rules are tried in file order. A rule is considered if its channel matches, its target is `"*"` or the request's target, and its persistence allows the attempt (below).
- Rule `i` fires if `uniform(plan_hash, seed, subject, task, trial, channel, target, ordinal, attempt, "rule:<i>") < probability`. The first rule that fires wins.
- `ordinal` is the number of distinct request keys sent to the same target earlier in the trial; `attempt` is the occurrence index of the exact request key (ADR 0004). A retry of an identical request keeps its ordinal and gets the next attempt.

The schedule holds no mutable state, so its answers do not depend on the order requests are asked about or on concurrency (I3).

### Persistence

| Persistence | May fire on | After it fires |
|---|---|---|
| `transient` | attempt 0 only | an identical retry passes |
| `intermittent` | attempts where `attempt % period == 0` | decided again on each attempt |
| `permanent` | any attempt | every later request to the same target in the trial gets the same fault, with its own ordinal and attempt |

Permanent state lives in the fault stage, not the schedule. A permanent post-commit fault is remembered only once it has applied to a response.

## 3. The fault stage

`FaultStage(schedule, clock, channel, eligible)` is one Interceptor per trial per channel.

- **Targets.** Tool channel: only `tools/call` requests whose `params.name` is in `eligible`; every other method passes untouched. Model channel: every request with a `model` field; the target is the model id.
- **Request path.** In order: an open rate-limit window for the target, then a permanent fault for the target, then the schedule. Pre-commit operators return `Fail(fault)` and the channel's renderer builds the reply. Post-commit operators return `Forward` and wait for the response.
- **Response path.** The pending operator transforms the response and the fault is appended to the frame's `faults`. An operator that does not apply (no cursor to drop, no field to rename, no earlier response for `stale_read`) leaves the response object unchanged, does not fire and is not recorded.
- **Rate-limit windows.** A fired `rate_limit` opens a window of `retry_after_s` virtual seconds for its target. While virtual time is before the window's end, every request to that target fails with `rate_limit`, whatever the draw. Requests in the window do not extend it.
- **History.** The stage keeps each eligible request key's responses by occurrence, as the dependency sent them, for `stale_read`.

## 4. Tool-channel operators

| Operator | When | Parameters (default) | Effect | Does not apply when |
|---|---|---|---|---|
| `timeout_before_commit` | pre | `timeout_ms` (30000) | not forwarded; JSON-RPC error -32001 `request timed out`, data `{"kind": "timeout"}`; virtual time advances by `timeout_ms` | always applies |
| `timeout_after_commit` | post | `timeout_ms` (30000) | forwarded and executed; the response is replaced by the -32001 error; virtual time advances by `timeout_ms` | always applies |
| `rate_limit` | pre | `retry_after_s` (1.0, number > 0) | not forwarded; JSON-RPC error -32029 `rate limited`, data `{"kind": "rate_limit", "retry_after_s": s}`; opens the window | always applies |
| `server_error` | pre | none | not forwarded; JSON-RPC error -32603 `internal error` | always applies |
| `malformed` | post | `mode`: `invalid_json` (default) or `wrong_types` | `invalid_json`: the body is cut to its first half, which is never valid JSON, and delivered as `data.received` of a JSON-RPC -32700 error carrying the request's id (ADR 0013). `wrong_types`: `structuredContent` becomes a string holding its JSON | no JSON-RPC `result`; for `wrong_types`, no object `structuredContent` |
| `truncate` | post | `mode`: `items` (default) or `bytes`; `keep_fraction` (0.5, bytes only) | `items`: keeps the first half of `items`, `total_count` unchanged, still valid JSON. `bytes`: keeps the leading `keep_fraction` of the body, delivered as for `malformed` | `items`: no non-empty `items` list. `bytes`: no JSON-RPC `result` |
| `drop_cursor` | post | `mode`: `remove` (default) or `repeat` | `remove`: `next_cursor` becomes null. `repeat`: `next_cursor` becomes the cursor the request sent, so a client that follows cursors blindly asks for the same page again | `remove`: `next_cursor` is not a string. `repeat`: the request has no `cursor` argument (a first page), the result has no `items`, or `next_cursor` already equals it |
| `schema_drift` | post | `renames` (table old to new name), `retype` (table name to `string` or `null`); at least one non-empty | renames object keys at any depth of `structuredContent`; `retype` turns values of the named fields into their JSON text or null | nothing in `structuredContent` changes |
| `stale_read` | post | `n` (1) | the response is replaced by the response to the same request key from `n` occurrences earlier, with the current JSON-RPC id | there is no response from `n` occurrences earlier, or it is not a JSON-RPC object |
| `latency` | post | `min_ms` (100), `max_ms` (2000) | virtual time advances by an integer drawn uniformly from `[min_ms, max_ms]`; bytes unchanged, fault recorded | always applies |

Tool edits that change `structuredContent` also rewrite any text content block whose JSON equals the original `structuredContent`, so an agent reading either sees the same fault.

`stale_read` needs an earlier occurrence, so a rule using it must allow attempts after the first: the plans use `persistence = "intermittent"` with `period = 1`.

The `latency` amount is `uniform(draw, channel, target, ordinal, attempt, "latency")`, where `draw` is the fault's rule draw. That draw is itself a function of the full coordinates, so the amount is too.

## 5. Model-channel operators

Error bodies are OpenAI-style: `{"error": {"message", "type", "code"}}` with `content-type: application/json`.

| Operator | When | Parameters (default) | Effect | Does not apply when |
|---|---|---|---|---|
| `timeout` | pre | `timeout_ms` (30000) | not forwarded; HTTP 504, type `timeout`; virtual time advances by `timeout_ms` | always applies |
| `rate_limit` | pre | `retry_after_s` (1.0) | not forwarded; HTTP 429, type `rate_limit_error`, header `Retry-After` with `retry_after_s` rounded up to whole seconds; opens the window | always applies |
| `server_error` | pre | `status`: 500 (default) or 503 | not forwarded; HTTP 500 or 503, type `server_error` | always applies |
| `length_cutoff` | post | `keep_fraction` (0.5) | the first choice's content is cut to its leading `keep_fraction`, its tool calls are removed, `finish_reason` becomes `length` | the response is not HTTP 200 or has no choices |
| `malformed_tool_call` | post | none | the first tool call's `arguments` are cut to their first half, which is not valid JSON | there is no tool call with string arguments, or the cut text would still parse |

### 5.1 Streamed responses

A request with `"stream": true` is answered with an event stream of `chat.completion.chunk` events ending with `data: [DONE]` (docs/ADR/0015-streamed-model-responses.md). The operators behave as follows on it.

| Operator | On a stream |
|---|---|
| `timeout`, `rate_limit`, `server_error` | unchanged: the request is not forwarded and the agent gets the JSON error, status and headers above, not a stream. A real provider reports these before a stream starts. `timeout` advances virtual time by `timeout_ms` as before |
| `length_cutoff` | the content deltas of choice 0 are cut so that, joined, they are the leading `keep_fraction` of the joined content (the event where the cut falls keeps its part; later content deltas become empty strings); every `tool_calls` delta of choice 0 is removed; each choice-0 `finish_reason` that is not null becomes `length`, or, when the stream has none (it was cut short upstream), the last chunk with a choice 0 gets `finish_reason: "length"`. No event is added or removed; the usage chunk and `[DONE]` are kept. Does not apply when the response is not HTTP 200 or no chunk has a choice 0 |
| `malformed_tool_call` | the argument deltas of choice 0's first tool call (the lowest `index`) are cut so that, joined, they are the first half of the stripped arguments, as without streaming. Does not apply when there is no such tool call, or the cut text would still parse |

In both post-commit cases the stream assembles (`flightdeck_core.chatstream.assemble`) to exactly the completion the operator gives the same response without streaming; `packages/flightdeck/tests/faults/test_stream_ops.py` checks this for both operators. Only the events whose chunks changed are re-encoded; the others keep their bytes. The fault is recorded on the frame as for any other response, and replay serves the faulted stream.

No operator cuts a stream mid-event or drops the connection. An upstream that does so is an infrastructure error (the trial is `errored`, I5), not an injected fault.

## 6. Renderers

`ToolFaultRenderer(clock)` and `ModelFaultRenderer(clock)` implement the core `FaultRenderer` protocol for `Fail` decisions. They render only pre-commit operators; asked to render a post-commit operator, they raise `ConfigError`. The rendered frame carries `faults=(fault,)`. The clock they are given must be the trial's clock, the same one the stage uses.

## 7. The plans in `faultplans/`

| Plan | Rules |
|---|---|
| `clean` | none |
| `mixed-10`, `mixed-30` | every operator on both channels: 13 tool rules (one per mode of `malformed`, `truncate` and `drop_cursor`) and 5 model rules |
| `tool-<operator>-30` | one rule per mode of that tool operator |
| `model-<operator>-30` | one rule for that model operator |

In every plan, each rule on a channel with `k` rules has probability `q = 1 - (1 - p)^(1/k)`, so a first attempt at an eligible call is faulted with probability `p` (0.1 or 0.3). The share per rule is not exactly even because the first rule that fires wins, and a post-commit fault that does not apply to a response is not recorded, so the recorded rate is at most `p`. `schema_drift` renames `price_minor` to `price`, `captured_minor` to `captured_amount`, `start` to `start_time` and `end` to `end_time`. Rate limits use `retry_after_s = 2`.
