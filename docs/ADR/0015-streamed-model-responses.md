# ADR 0015: streamed model responses are held whole and replayed event by event

Date: 2026-12-20. Status: accepted.

## Context

An OpenAI-compatible client that sends `"stream": true` gets a `text/event-stream` body: events separated by a blank line, each `data: <chat.completion.chunk JSON>`, then `data: [DONE]`. Content and each tool call's arguments arrive in pieces spread over many events. Until now the gateway refused such requests with HTTP 400 `stream_not_supported`.

The pipeline works on whole frames: redaction rewrites a response before any stage sees it (ADR 0002), the cassette stores and serves a response body, and post-commit faults transform a response. A stream has to fit that model without weakening any of the three: no secret may reach a cassette or the agent (I4), replay must serve what the agent saw (I2), and strict replay must make no upstream call.

## Decision

1. **The stream is one response frame.** The provider sends the agent's request bytes upstream unchanged and reads the event stream to its end; the frame's body is the exact bytes received and its `content-type` is `text/event-stream`. The simulated model answers a streamed request with the same completion as a stream of chunks (`flightdeck_core.chatstream.completion_stream`, 16 characters of content or arguments per chunk).
2. **The cassette stores the bytes, nothing derived.** A streamed step is an ordinary step record: the request as sent, the response body as exact text (after redaction and faults), its status and its allow-listed headers, which include the content type. Readers that need structure (the report, the diff, the trial's token count, the fault operators) assemble the chunks into the equivalent `chat.completion` object with `flightdeck_core.chatstream.assemble`, a pure function of the stored bytes. No contract or schema changes.
3. **`stream` and `stream_options` are part of the request key.** They change the response format, so `norm-model-v1` keeps them, as it keeps every field it does not list. A streamed request never replays a non-streamed recording, and the reverse.
4. **Chunk boundaries are the event boundaries.** The gateway writes a successful event stream one event per HTTP body chunk (`StreamingResponse`, `transfer-encoding: chunked`), in record and in replay alike, so the agent's client sees the same events in the same order with the same bytes. How the upstream's bytes were packed into TCP segments is not recorded; no client may depend on it.
5. **Virtual time does not advance between chunks.** A streamed exchange is one step at one virtual time, like any other. Wall-clock gaps between chunks upstream are not recorded and not replayed; only faults move the virtual clock (ADR 0004).
6. **Redaction reads the stream as a whole.** Each event is redacted as a JSON body, and then each run (the text one delta field makes up across events) is joined and redacted, so a secret split across chunks is replaced by its placeholder in the event where it starts and removed from the events after it (`flightdeck/redaction/stream.py`). Only responses are read as streams; a request is always redacted as a body.
7. **Post-commit faults edit chunks.** `length_cutoff` and `malformed_tool_call` change the chunks so the stream assembles to the completion the operator gives without streaming; the stream stays well formed and ends with `[DONE]` (docs/FAULTS.md section 5.1). Pre-commit faults answer with the same JSON error and status as before: a real provider reports such errors before a stream starts.
8. **Tokens come from the usage chunk.** With `stream_options.include_usage` the last chunk carries `usage`; the trial's token counts and the provider's quota settlement read it. Flightdeck does not add `include_usage` to the agent's request, because that would change the bytes sent and the chunks received. A stream without a usage chunk settles the quota reservation at its estimate (characters over four plus `max_tokens`), which is an upper bound, and counts zero tokens in the trial's outcome, as for a non-streamed response without `usage`.

## Consequences

- Strict replay of a streamed trajectory makes zero upstream calls and spends zero tokens, measured by the same counters as for non-streamed calls (`packages/flightdeck/tests/runner/test_streaming.py`, `tests/e2e/test_streaming.py`).
- The agent receives the first event only after the upstream has sent the last one. Time to first token through Flightdeck is the whole response time; agents that measure it, or that cancel a stream part way, are not tested faithfully. Holding the stream is what lets redaction catch a secret split across chunks before any byte reaches the agent or the disk, and lets faults and the cassette work on a complete response.
- An upstream that drops the connection mid-stream is an infrastructure error (`ProviderError`): the trial is `errored`, nothing partial is recorded.
- A stream cut short by an upstream that still closes cleanly (no `[DONE]`) is recorded and replayed as received; assembly reads the events it has.
- There is no stream-only fault operator (cut the stream mid-event, drop the connection after the last chunk). Adding one changes the fault-plan contract (`flightdeck/contracts/faultplan.py`, `schemas/fault-plan.schema.json`) and is left for a change on `main`.

## Rejected

- **Forwarding chunks as they arrive.** Redaction would have to decide on each event before seeing the next, so a secret split across two events would reach the agent, and the cassette would hold either the unredacted first piece or a different stream from the one the agent saw.
- **Storing the assembled completion instead of the bytes.** Replay would have to re-chunk it, and the agent would see different events from the ones it saw while recording.
- **Storing both the bytes and the assembled completion.** Two copies that can disagree, a cassette contract change, and nothing that the assembly function cannot give from the bytes.
- **Recording per-chunk timing and replaying it.** Real-time sleeps in replay make it slower and nondeterministic for no verdict the gate uses.
- **Dropping `stream` in normalisation.** The response format depends on it; a non-streaming agent would be served an event stream.
