# Design

Flightdeck is a regression gate for tool-using LLM agents. It sits between an agent and both of its dependencies, the model API (OpenAI-compatible HTTP) and its tools (MCP), records and replays whole trajectories, injects seeded faults on both channels, and decides whether a candidate agent regressed against a baseline.

This document is the reference for how it works and why. Decisions with alternatives worth recording are in `docs/ADR/`.

## 1. Architecture

```
             +------------------------ trial session ------------------------+
             |  Context per exchange: step, request key, occurrence, vtime   |
  agent  --->|  model pipeline: redaction > policy > cassette > faults > provider  ---> model API
  (loop) --->|  tool pipeline:  redaction > policy > cassette > faults > forward   ---> MCP tool server
             |  one hash chain over both channels, one cassette per trajectory |
             +---------------------------------------------------------------+
```

- `flightdeck-core` holds what a future interceptor needs and nothing else: frame types, MCP framing for both eras, byte transports (stdio, and the server side of Streamable HTTP with its event stream codec and local-callers guard), the reader for streamed chat completions (`chatstream`), the stage pipeline and the `Interceptor` protocol (`docs/contracts/interceptor.md`).
- `flightdeck` holds everything else: cassettes, redaction, faults, the trial session, the model gateway, the tool proxy (stdio and Streamable HTTP), providers, the quota ledger, the runner, statistics, the gate, reports and the CLI.
- `flightdeck-subjects` holds what Flightdeck is tested on: three SQLite-backed MCP tool servers, the `loop` agent (and the same agent as LangGraph graphs, `graph`, behind the optional `langgraph` extra; docs/SUBJECTS.md section 2.4), 24 tasks with deterministic checkers, and the simulated model. It never imports Flightdeck; Flightdeck loads it by import string from `flightdeck.toml`.

### 1.1 Execution modes

The same pipeline and stage classes run in two topologies (ADR 0003).

- **In-process harness.** Used by the runner, the gate and the corpus recorder. One asyncio loop runs the agent coroutine, both pipelines, the simulated model and long-lived tool server instances. The agent receives its dependencies through configuration only: an `httpx` transport bound to the gateway ASGI app and an MCP transport bound to the tool pipeline. Messages still travel as bytes, so framing, redaction, keys and recording are exactly as in production.
- **Process mode.** What a user runs in front of their own agent: `flightdeck gateway` serves the model API and a hub on 127.0.0.1; the agent's MCP server command is replaced by `flightdeck proxy -- <server command>`, which wraps the tool server subprocess, forwards bytes unchanged and uses the hub for the trajectory's step order, cassette and fault decisions. A server reached by URL is fronted by `flightdeck proxy --upstream <URL>` instead, which listens on 127.0.0.1 for the agent's Streamable HTTP client (section 1.3). The e2e harness (`tests/e2e/`) runs the stdio form with real processes.

### 1.2 Data flow for one exchange

1. The transport reads one message as bytes. Framing classifies it without re-encoding.
2. The session builds a `Context`: step index, the redacted and normalised request's key, its occurrence index, virtual time.
3. Stages run in slot order. In record mode the cassette forwards and records the response; in replay it answers from the recording or raises a divergence; in replay-then-live it switches to live on the first request that misses and records a branch (a notification never starts one); until then every served tool request is also run on the live tool server and its answer dropped, so the branch continues from the state the prefix left (ADR 0003).
4. The fault stage asks the seeded schedule whether this (target, ordinal, attempt) gets a fault. Faults that must not reach the dependency (`timeout_before_commit`, `rate_limit`) are returned as `Fail`; faults that need the dependency to run (`timeout_after_commit`, `truncate`, `schema_drift`, ...) transform the response.
5. The cassette appends a step record with `prev` pointing at the previous record's hash.

### 1.3 Tool-channel transports

The tool pipeline is the same for every transport; only the ends differ (ADR 0016).

- **stdio.** A frame is one line without its newline. `TransportUpstream` matches responses to requests by JSON-RPC id; server messages that answer nothing are written to the agent unchanged.
- **Streamable HTTP.** A frame is one POST body, or the `data` of the one event in a `text/event-stream` answer that carries the response. Everything HTTP-only (the client's era headers to forward, the session, the stream for server messages) travels beside the frame in an `HttpCall` that the listener enters and the upstream reads, so the `Upstream` protocol and every stage are unchanged. Request frames record `content-type`, `mcp-protocol-version`, `mcp-method` and `mcp-name`; response frames record the upstream's `content-type` and HTTP status, and replay answers in that format with that status. Stateful-era sessions are the proxy's own, issued on `initialize`; the upstream's session id stays inside the proxy, and neither is recorded, so replay needs no upstream. One proxy process is one trajectory, whatever number of sessions a client opens through it. There is no GET event stream (405).

Both listeners in Flightdeck (the gateway and the HTTP proxy) bind 127.0.0.1 and share one guard (`flightdeck_core/local_callers.py`): a Host that is not a loopback name, or any Origin header, is refused with 403.

## 2. Cassettes

A cassette is a directory with `manifest.json` and `frames.jsonl` (one canonical JSON step record per line). Bodies over 64 KiB go to `<corpus>/blobs/<sha256>`. See `flightdeck/contracts/cassette.py` and `schemas/cassette-*.schema.json`.

- **Canonical JSON** (`flightdeck/canonical/json.py`): UTF-8, sorted keys, no insignificant whitespace, integers unchanged, shortest round-trip floats; NaN and infinities are rejected.
- **Request key**: `sha256(channel || 0x00 || canonical(normalise(request)))`. Normalisation is a declared, versioned rule set per channel; it never touches message content, tool arguments, tool schemas, model name, temperature or seed.
- **Occurrence index**: identical requests in one trajectory are told apart by `(key, occurrence)`, so a retried request replays the second recorded response.
- **Matching rule**: strict replay answers a request only from the step with the same channel, key, occurrence and frame kind, and only when the virtual time is also the same. Virtual time moves when the agent waits, so an agent that stops honouring Retry-After sends the same bytes earlier and diverges. No header is part of the key.
- **Hash chain**: each record stores `prev`; the trajectory hash is the last record's hash. Replay recomputes the chain.
- **Bodies are stored as exact text** inside the canonical record, not as parsed JSON, so replay serves the bytes the agent saw when recording. Agents that serialise tool results into the next prompt would otherwise see reordered keys and diverge.
- **Streamed model responses** (`"stream": true`) are one response frame holding the whole event stream: the provider reads it to the end, redaction joins the text the chunks spread over several events, faults edit chunks, and the cassette stores the exact bytes with their `text/event-stream` content type. The gateway writes the stream one event per body chunk in record and in replay; `stream` is part of the request key; virtual time does not advance between chunks. Readers that need structure assemble the chunks with `flightdeck_core.chatstream.assemble` (ADR 0015).

## 3. Faults

Fault plans are TOML (`schemas/fault-plan.schema.json`). A rule names a channel, a target, an operator, a probability and a persistence. Whether a rule fires is `uniform(plan_hash, seed, subject, task, trial, channel, target, ordinal, attempt, "rule:<i>") < probability` (ADR 0004). Every injected fault is recorded next to the frame it affected.

Infrastructure errors that Flightdeck did not inject (a real 429, a crashed tool server) never count as agent failures: the trial is `errored`, excluded from statistics, and counted. `errored` is reserved for those and for Flightdeck's own bugs. An exception raised by the agent's own code, and an agent that does not finish within the trial timeout, are agent failures: the trial is `fail` with the error recorded. The gate refuses to pass when more than 10% of the candidate trials it drew were excluded (ADR 0012, addendum 2026-12-20).

## 4. Statistics and the gate

- Per-task success: Wilson 95% interval.
- pass^k: unbiased estimator C(c, k) / C(n, k) per task, averaged over tasks, with a task-level bootstrap interval (10,000 seeded resamples). Tasks with fewer than k completed trials are excluded and listed (I9).
- Pairing: a candidate trial is paired with the baseline trial with the same (task, fault plan, seed, trial index), so both face the same fault schedule.
- Two sequential tests run on the pairs (ADR 0012). The first looks only at discordant pairs, where one agent passed and the other failed: H0 q = 0.5 against H1 q = q1, where q is the probability that such a pair is a regression and q1 = (1 + minimum effect) / 2. It decides `regression`. The second looks at the rate of regression pairs among all pairs, so a candidate that behaves like the baseline can pass. Safety outcomes are gated separately: one duplicate side effect or false confirmation that the baseline did not show is a regression at once.
- Sampling order: keys are drawn in rounds. Each round holds every task under every gate fault plan once, in an order shuffled from the gate seed, and no pass is allowed before one full round has been counted.
- Strategies: fixed-n (n = 8 per task per gate fault plan), sequential (seeded rounds until one of the two tests decides or the budget is spent), and sequential with replay-based impact selection. Impact selection first replays the candidate against the recorded trajectories of the gate's own fault plans (`clean` and `mixed-30`: 384 of the 744 in the corpus); tasks whose trajectories all replay without divergence cost nothing. It proves nothing about paths that were never recorded; the mutant suite measures how often that matters.
- What is compared: `flightdeck gate` runs the agent code in the working tree against the baseline outcomes recorded with the corpus, so a change is never compared with itself (docs/CLI.md, `gate`).

## 5. Invariants

Each has Hypothesis property tests and, where cheap, a runtime check.

- **I1.** Replay never serves a response for a request that does not match a recorded request exactly after declared normalisation.
- **I2.** A replayed trajectory that completes without divergence made the recorded requests in the recorded order, got the recorded responses and declared the recorded final status, so it stands for the recorded hash chain and keeps the recorded verdict. Replay checks the recorded chain and compares step, channel, key and occurrence. It does not recompute the final state: no tool server runs in strict replay, so there is no state to compare. That the state would be the same rests on I7.
- **I3.** Fault schedules are a pure function of (plan, seed, subject, task, trial, channel, target ordinal, attempt). They do not depend on execution order or concurrency.
- **I4.** No value matched by the redaction rules is ever written in a frame body to a cassette, or to the run store, the log file or `site/data/`. Two gaps are known. The gate worker and `flightdeck proxy` write warnings and exception text to standard error without passing it through the redactor. A step record also stores the JSON-RPC method name as it was sent, so a secret used as a method name would be kept; the corpus scan is the check for that.
- **I5.** Infrastructure errors are never counted as agent failures.
- **I6.** The gate never returns `pass` without either a complete replay match for every affected task or a completed sequential test at the stated error rates. Budget exhaustion returns `inconclusive`, never `pass`.
- **I7.** Tool servers are deterministic in (seed state, request sequence, virtual clock).
- **I8.** The quota ledger never lets a run exceed a configured provider limit, counting failed attempts.
- **I9.** pass^k uses only tasks with at least k completed trials; excluded tasks are listed in the output.
- **I10.** The proxy forwards unmodified frames byte for byte.

## 6. Retention

- Run store: every trial of the last 20 runs per suite plus every run marked baseline; `flightdeck gc` prunes the rest and vacuums.
- Cassettes: blobs no manifest references are garbage-collected.
- Logs: rotating, size-capped (`retention.log_max_bytes`, `retention.log_backups`).
- `site/data/` holds aggregates, the demo scenarios and the labelling set (`labels.json`: at most 100 trajectories, with the text of each step cut short). It never holds a whole corpus.

## 7. Fork (not built)

`flightdeck fork <trajectory> --step N --fault <spec>` is reserved for a debugging tool that would replay a prefix for free and run the suffix live. It is not implemented: the command exits 3 and changes nothing. If it is built it will not be used to estimate pass^k: conditioning every trial on one sampled prefix estimates success given that prefix, not success of the agent, and the error compounds with how informative the prefix is.

## 8. Rejected alternatives

| Alternative | Why not |
|---|---|
| Fuzzy or nearest-neighbour matching inside the gate | Serving a recorded response for a changed request masks exactly the regressions the gate exists to find. An `explore` mode for debugging has a reserved name but is not built: every command refuses it, and a test pins that for the gate. |
| SQLite as the cassette source format | Not diffable in review. Cassettes are directories of canonical JSON lines; SQLite is used for the run store. |
| An LLM judge as the primary scorer | Adds cost and non-determinism to every verdict. Deterministic state checks score outcomes; a judge is optional and only for free-text quality. |
| Wilson intervals for pass^k | Wrong unit of resampling: trials within a task are not independent draws of the quantity. The task is resampled (bootstrap). |
| Prefix forking for pass^k estimation | Biased by conditioning on one sampled prefix (section 7). |
| Interception through FastMCP's proxy | It decodes and re-encodes frames and bridges eras, so what is recorded is not what was on the wire (ADR 0006). |
| Encryption at rest for cassettes | No threat it addresses for redacted, synthetic data, and it adds key management. |
| A FastAPI backend | There is no public API to document; the UI reads static files. |
| Chart, animation and 3D libraries | Bundle size and frame rate; what the site draws is small enough to write by hand (section 10). |
| Claiming a network sandbox without OS isolation | Tool servers get audit hooks, a scrubbed environment and resource limits. That is stated as what it is, not as a sandbox. |
| Behavioural fingerprint tests as the gate signal | Verdicts that cannot be explained to a reviewer. The gate explains each decision with paired trajectories. |

## 9. The judge

Deterministic state checks are the score. The judge is optional and exists only for E7: `flightdeck judge` asks a model (by default the local llama.cpp server) to label each trajectory of the labelling set `pass` or `fail` from the task, the step lines the labelling view shows and the agent's final summary, and `flightdeck judge-agreement` compares those labels with the owner's (Cohen's kappa, at least 30 owner labels). A judge label never changes a verdict, a gate decision or a reported rate.

- **Determinism.** The prompt is versioned in `flightdeck/report/judge.py` (`judge-v1`); its id and hash, the model, the seed and the provider's `extra_body` are recorded in the judge file, and a resumed run with other settings is refused. Requests use temperature 0, a fixed seed and an 8-token bound. A test pins the prompt hash, so the prompt cannot change without a new id.
- **Strict answers.** Only an exact label value (case, surrounding whitespace and one trailing full stop aside) is a label. Anything else is stored as `unparseable` with the raw answer and is left out of kappa and counted, rather than mapped to the nearest label.
- **Owner labels stay the owner's.** The build produces the labelling view, the judge and the agreement computation; it never creates, simulates or pre-fills owner labels. The judge file is a JSON object with `kind` `flightdeck-judge-labels`; owner labels are the list the UI exports. `judge-agreement` and `label-export` refuse a judge file in place of owner labels, and `judge-agreement` accepts only a judge file as `--judge` (docs/ADR/0014-judge-file.md).
- **Cost.** One request per trajectory, sequential, through the same provider adapter, key rules and quota ledger as trials. The file is rewritten after every answer, so a stopped run resumes with `--resume`.

## 10. The UI

The site in `ui/` is static. It has no server of its own and shows only what `flightdeck report` wrote.

- **Files are the API.** The pages fetch JSON from `site/data/`, which is copied next to the build. The types in `ui/src/generated/` are generated from `schemas/`, so a change of contract fails the type check. `flightdeck ui` and a static host serve the same files. The labelling view keeps labels in the browser's local storage and exports a file; nothing is sent anywhere.
- **Views.** The flight-track replay of one scenario (the landing view), reliability, the gate board, labelling, and the open items with the command for each experiment that has not run.
- **Canvas without libraries.** Animated instruments are drawn on a 2D canvas through `ui/src/design/useCanvas.ts`, which scales for the device pixel ratio, stops the loop when the canvas is off screen or the tab is hidden, and draws the settled frame once under reduced motion. Text, tables and controls stay in the document, so they can be read, searched and used from the keyboard.
- **Night and day tokens.** Colours, type, spacing and motion live in `ui/src/design/tokens.css` and `motion.ts`. Night is the default and day is chosen with `data-theme`. A colour has one meaning in both themes and always comes with a word or a shape. `ui/DESIGN_BRIEF.md` describes the look.
- **Recorded content is hostile input.** It is rendered as text only, under a Content-Security-Policy that allows no inline script and no remote origin (docs/THREAT_MODEL.md).
