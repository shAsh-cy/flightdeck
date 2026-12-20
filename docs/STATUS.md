# Status

Phase: 2 (integration). Workstreams W1 to W9, the e2e harness, the mutant set and the head-to-head are merged. Phase 0 contracts are tagged `phase0`; the mutant predictions are tagged `e2-predictions`. Updated by the lead and by `scripts/status_gate.py` every time a gate runs.

## Gates

<!-- GATES:BEGIN -->
| Gate | Result | Seconds | Commit | When (UTC) |
|---|---|---|---|---|
| check | pass | 235 | cbc9577 | 2026-12-20 07:41 |
| check-fast | pass | 427 | 4bd6562 | 2026-12-20 12:13 |
<!-- GATES:END -->

## Claims

C1 and C2 values are from the simulated model: simulated model, not a measurement of any LLM.

| Claim | Measured value | Command |
|---|---|---|
| C1 replay is sound and free | 744 of 744 trajectories replayed with identical chain, final state and verdict, 0 model tokens, 0 tool side effects, simulated model (`results/replay-fidelity.json`; last run at f9284ee). 0 masked changes in 60 mutant gate runs (`results/mutants.json`). | `flightdeck replay --corpus sim --all --json`, `make mutants` |
| C2 the gate has teeth at a stated cost | Tier 1, simulated model: fixed-n 11 of 15 mutants in 5051 candidate trials, sequential 10 of 15 in 885, sequential with impact selection 10 of 15 in 378; 0 of 5 null changes flagged by each; median estimated tokens per decision 6924, 2792 and 3352 (`results/mutants.json`; docs/MUTANTS.md has a decision for every miss). Monte Carlo of the decision rule: verdict pass, type I error at most 0.038, power at delta 0.2 at least 0.92 (`results/stats-validation.json`). | `make mutants`, `make stats-validate` |
| C3 reliability is reported honestly | not run on a real model; local-model smoke run in progress | `make exp-local`, `make exp-groq MODEL=...` |

## Missed targets

From `results/perf.json` (E5, `make perf`, five runs at commit 6cd7d26, WSL2 on 6 cores shared with a mutant run; the load average, 3 to 7, is from `uptime` and not recorded in the file). Medians across runs; docs/PERF.md has the minimum and maximum and how each part was measured.

| Target | Measured | Main cost |
|---|---|---|
| Tool channel p50 overhead at most 1 ms (floor 2.59 ms, so 1 ms applies) | 18.14 ms | measured: the fsync of each step to the spool, 11.37 ms per call (the `spool` stage), and under 0.1 ms for the six pipeline stages together; the other 6.7 ms is not timed (likely the second stdio hop through the proxy process and the hub step ticket) |
| Tool channel p99 overhead at most 3 times p50 (54.43 ms) | 59.48 ms | not attributed: no stage records a p99 (fsync tail latency is a guess) |
| Model channel p50 overhead at most 1 ms (floor 1.52 ms) | 3.36 ms | a second HTTP hop (agent to gateway, gateway to upstream); one hop's floor here is above 1 ms on its own |
| Model channel p99 overhead at most 3 times p50 (10.07 ms) | 17.76 ms | not attributed: no stage records a p99 |

The targets are unchanged. Meeting them would need an in-process transport or an fsync policy other than one per step, and neither is built.

## Unexercised

- `.github/workflows/ci.yml` and `.github/actions/flightdeck-gate/action.yml`: run only after the owner pushes (docs/PUBLISHING.md).
- Hosted providers (`make exp-groq`): tested against a local fake of the OpenAI-compatible API only; no hosted key is used during the build.
- Streaming against llama-server, Groq and OpenRouter, and `flightdeck judge` with a hosted provider: tested against a local fake of the OpenAI-compatible API only.
- The Streamable HTTP proxy: tested in process against the MCP SDK's server and client on loopback (`packages/flightdeck/tests/runner/test_http_process.py`); the e2e harness does not run it as separate processes, and no HTTP MCP server other than the SDK's has been tried.
- The `graph` agent in a gate run, and LangGraph 1.3 (not in the local package cache).

## P1 and P2

- P1 built: the MCP Streamable HTTP transport for the proxy (`flightdeck proxy --upstream URL`, docs/ADR/0016-streamable-http-proxy.md). Not supported: a standalone GET event stream (405; server messages outside a request are not relayed), resumption (`Last-Event-ID`), SSE event types other than `message`, and servers that need `Authorization` or cookies, which are not forwarded.
- P1 built: the LangGraph subject, the `graph` agent (`flightdeck_subjects.agents.graph`, extra `flightdeck-subjects[langgraph]`, LangGraph 1.2.25 per the ADR 0001 addendum), one StateGraph per tool server over the loop agent's channels. One task per server records and strictly replays through Flightdeck with zero model tokens and tool forwards. `flightdeck record` and `replay` have no `--agent` option; the graph agent is reached through `gate --baseline/--candidate`.
- P1 built: streaming (SSE) on the model channel. `"stream": true` works in record, strict replay and replay-then-live with the simulated model and OpenAI-compatible providers. The whole stream is received before the agent gets its first event (docs/ADR/0015-streamed-model-responses.md). No fault operator cuts a stream mid-event or drops the connection after the last chunk; adding one changes the fault-plan contract.
- P1 built: the judge labeller. `flightdeck judge` labels the labelling set pass or fail with a model (default `local`, prompt `judge-v1`, temperature 0, fixed seed) into a judge file that `judge-agreement --judge` reads; the owner-label readers refuse a judge file (docs/ADR/0014-judge-file.md). Exercised on 3 trajectories of `cassettes/sim` with the local model, 208.7 to 242.9 s per call (timed in the shell during development, not recorded under `results/`). The 100-trajectory judge run and E7 are not run: E7 waits for the owner's labels.
- P2: forking a trajectory at a step from the UI is not built.

## Known issues

- Process mode (gateway plus proxy) and the in-process harness give different virtual times under timeout and latency faults (docs/ADR/0003-execution-modes.md, addendum).
- Logs are not redacted. The gate worker and `flightdeck proxy` write warnings and errors to stderr with exception text that has not passed through the redactor; cassettes, results and site data are redacted and scanned. Low: the subjects carry no secrets, and the logs are not committed.
- `flightdeck.toml` is trusted input. A change to it can add upstream hosts to the allow-list or point `api_key_env` at another variable; review it like code (docs/THREAT_MODEL.md).
- Known redaction misses, found by the security review: a 48-character hex string, a secret split by dots into short segments, and an `sk-` key shorter than the pattern requires. The corpus is synthetic and carries none.
- In strict replay the Streamable HTTP proxy answers a notification or an unknown message with 202, because the upstream's own answer to those is relayed when recording but not recorded.
- In replay-then-live the shadow run of the replayed prefix sends the redacted request bytes to the live tool server, not the agent's original bytes. The subjects' tool requests contain nothing redaction changes (docs/ADR/0003-execution-modes.md, addendum). Shadow mismatches are counted per trial and logged, and are not yet part of `TrialResult`.
- Statistics, low: the task-level bootstrap for pass^k undercovers with only 24 tasks, so its 95% intervals are somewhat narrower than nominal; the gate's sampling within a round is without replacement, which the error bounds treat as with replacement (docs/ADR/0012-gate-tests.md, addendum of 2026-12-20); and the Monte Carlo draws up to 400 pairs where the default corpus has 384 keys.
- Fixed during integration, recorded here because earlier runs were affected: worker state folders were shared between processes on one machine (fixed in 2844e9b), and the trial bound was a fixed 600 s, too short for the local model on this CPU (now `trial_timeout_s` per provider).

## Open TODOs

None.

## Workstreams

The runner, statistics, gate and report work (one workstream in the original plan) was split into three so each fits one owner: W6 runner, run store and CLI; W8 statistics and gate; W9 reports, scenarios and the perf harness. All nine are merged into main.

## Next steps

Finish the Tier 1 mutant run and `docs/MUTANTS.md`, run `make perf`, generate the report and site data, then Phase 3: reviews, the UI review loop, the soak run and a fresh-clone `make full`.
