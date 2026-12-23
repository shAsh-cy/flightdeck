# Performance

How Flightdeck's overhead is measured (docs/EXPERIMENTS.md, E5), the targets, and the latest results. The results block below is rewritten by the harness; do not edit it by hand.

## Method

Two floors are measured for real, each against a server in its own subprocess that answers with fixed content, so a floor measures transport and framing rather than work:

- **Tool floor.** An MCP SDK client (`mcp.Client` with `StdioServerParameters`) calls the one tool of an MCP SDK server (`mcp.server.mcpserver.MCPServer`) over stdio.
- **Model floor.** httpx posts a chat completion request to an OpenAI-compatible stub (Starlette) served by uvicorn on 127.0.0.1.

Through Flightdeck, the same round trips run with the tool server wrapped by `flightdeck proxy` and the stub behind the gateway, in record mode, so every stage runs. Overhead is the through-Flightdeck latency minus the floor measured in the same run. The stage breakdown times each pipeline stage on its own (framing, normalise and hash, redaction, cassette write, cassette lookup, fault decision, forward) on a representative `tools/call` frame. The attribution times the same work, and everything around it, inside the running processes.

- **Hosted trajectory.** Each run makes a throwaway project with the repository's configuration, a provider `perf-stub` pointing at the floor's stub, and a salt outside the project, then starts `flightdeck gateway --task refunds-01` (process mode, record, plan `clean`) with that provider. The gateway is the one users run, served by uvicorn on 127.0.0.1.
- **Model through Flightdeck.** httpx posts the floor's request to the trajectory's `model_base_url`. The model pipeline runs policy, redaction, the cassette record stage, the fault stage and the OpenAI-compatible provider, which forwards to the stub.
- **Tool through Flightdeck.** The SDK client starts `flightdeck proxy --hub <hub> --token <token> -- python -m flightdeck.report.perf_servers mcp` with the project's configuration. The proxy runs the tool pipeline in process mode: a step ticket from the hub over loopback HTTP, redaction, the cassette record stage appending the step to the trajectory's spool file, the fault stage, then the server.
- **Stages** (`report/perf_stages.py`): framing is `classify` and `frame_from_info`; normalise and hash is `key_of`; redaction is the redactor on a frame with nothing to redact; cassette is the record stage's write (one draft appended to the writer); cassette lookup is the replay stage's exact lookup and the recorded response's frame, over the steps of one recorded trajectory in turn, each a hit; fault decision is the seeded schedule under `mixed-30`; forward is `TransportUpstream.forward` to an echo server over in-memory transports, awaited on the harness's event loop; spool is `FileDraftSpool.append`, one draft written to a spool file in the system temporary folder, as the stdio proxy does for every tool step in process mode before it answers.
- **Attribution** (`report/perf_trace.py`, `report/perf_attribution.py`): one more session per channel and run, with the gateway and the proxy started by a launcher that wraps named functions in timers and then runs the CLI unchanged. The clock is shared by every process on the machine, so each span falls into the client call it belongs to. Nested spans are subtracted from the span around them, and each part is the median over calls.
  - Tool channel: `ticket` is the request for a step ticket without the hub's handler, `hub` is that handler, `loop` is the time in the proxy between spans, and `relay_hop` is what a process that only copies bytes adds to the floor, measured beside a floor of its own.
  - Model channel: `handler` is the gateway's own code around the pipeline, `quota` is the ledger's two transactions, and `upstream` is the gateway's own HTTP round trip to the stub.
  - `unattributed` is the published p50 overhead minus the sum of the parts. It is a remainder, not a measurement: it also holds the difference between a sum of medians and a median of sums, and the noise between sessions, so it can be negative.
- **Replay throughput** (`report/perf_replay.py`): `flightdeck replay` over a fixed sample, trial 0 of all 24 tasks in `cassettes/sim` under `clean` and `mixed-30` (48 trajectories), in one process and a throwaway project. The time runs from the start of the first trajectory to the end of the last, without start-up. The run fails if any trajectory does not match its recording. The stages timed never yield to another trajectory, so their times add up. Each trial's SQLite state is in `/dev/shm` when the machine has it, so `seed_state` does not include disk flushes there; without it the state is in the project's local folder and the rate is lower.

Each run starts a fresh server subprocess, sends 200 untimed round trips to warm up, then times 2000 round trips with `time.perf_counter_ns` and keeps their p50 and p99 (nearest rank). There are five runs; each metric is reported as the median across runs with the minimum and maximum. The machine (CPU model, logical CPUs, memory, OS, Python) and the commit are recorded with the results; a commit ending in `-dirty` means the working tree had uncommitted changes to tracked files.

Commands:

- `make perf` runs five runs, writes `results/perf.json` and rewrites the block below.
- `make perf-smoke` does one short run and writes nothing.

The through-Flightdeck probes and the stage timers are registered in `packages/flightdeck/src/flightdeck/report/perf_registry.py`.

## Targets

From E5, unchanged:

- p50 overhead at most 1 ms or 10% of the floor, whichever is larger.
- p99 overhead at most 3 times the p50 overhead.

A target is revised only with the measurement that justifies it, recorded in this file before any optimisation.

## Results

<!-- PERF:BEGIN -->
Machine: AMD Ryzen 7 7840HS w/ Radeon 780M Graphics, 6 logical CPUs, 11.7 GiB memory, Linux 6.6.87.2-microsoft-standard-WSL2 x86_64, Python 3.13.18. Commit: eddf6c8b7ab4. Runs: 5.
Command: `python -m flightdeck.report.perf --runs 5 --out results/perf.json`.

| Metric | Median | Min | Max | Target | Met |
|---|---|---|---|---|---|
| MCP stdio round trip, SDK client to SDK server (floor), p50 | 1.950 ms | 1.739 ms | 2.075 ms | none (floor) | n/a |
| MCP stdio round trip, SDK client to SDK server (floor), p99 | 3.326 ms | 3.024 ms | 3.551 ms | none (floor) | n/a |
| MCP stdio round trip, SDK client to SDK server, overhead through Flightdeck, p50 | 1.083 ms | 1.053 ms | 1.167 ms | at most 1 ms or 10% of the floor, whichever is larger | no |
| MCP stdio round trip, SDK client to SDK server, overhead through Flightdeck, p99 | 1.688 ms | 1.292 ms | 1.913 ms | at most 3 times the p50 overhead | yes |
| HTTP round trip, httpx to an OpenAI-compatible stub (floor), p50 | 1.188 ms | 1.129 ms | 1.230 ms | none (floor) | n/a |
| HTTP round trip, httpx to an OpenAI-compatible stub (floor), p99 | 2.226 ms | 2.127 ms | 2.467 ms | none (floor) | n/a |
| HTTP round trip, httpx to an OpenAI-compatible stub, overhead through Flightdeck, p50 | 1.590 ms | 1.319 ms | 1.988 ms | at most 1 ms or 10% of the floor, whichever is larger | no |
| HTTP round trip, httpx to an OpenAI-compatible stub, overhead through Flightdeck, p99 | 4.113 ms | 3.642 ms | 5.011 ms | at most 3 times the p50 overhead | yes |
| Strict replay of whole trajectories, one process | 48.4 trajectories/s | 43.3 trajectories/s | 49.8 trajectories/s | none | n/a |

| Stage | Median per call |
|---|---|
| framing | 1.97 us |
| normalise_hash | 7.13 us |
| redaction | 9.80 us |
| cassette | 0.95 us |
| cassette_lookup | 1.56 us |
| fault_decision | 42.75 us |
| forward | 19.46 us |
| spool | 12.84 us |

| Part of the tool channel's p50 overhead | Median | Share |
|---|---|---|
| framing | 15 us | 1% |
| redaction | 115 us | 11% |
| key | 31 us | 3% |
| ticket | 413 us | 38% |
| hub | 30 us | 3% |
| cassette | 4 us | 0% |
| spool | 40 us | 4% |
| faults | 7 us | 1% |
| loop | 40 us | 4% |
| relay_hop | 197 us | 18% |
| unattributed | 190 us | 18% |

| Part of the model channel's p50 overhead | Median | Share |
|---|---|---|
| handler | 157 us | 10% |
| redaction | 53 us | 3% |
| key | 24 us | 2% |
| cassette | 4 us | 0% |
| faults | 14 us | 1% |
| quota | 210 us | 13% |
| provider | 34 us | 2% |
| upstream | 1220 us | 77% |
| unattributed | -124 us | -8% |

| Part of one trajectory's strict replay | Median | Share |
|---|---|---|
| seed_state | 1373 us | 7% |
| load_cassette | 1646 us | 8% |
| redaction | 7238 us | 35% |
| key | 600 us | 3% |
| lookup | 502 us | 2% |
| other | 9120 us | 45% |
<!-- PERF:END -->

## Notes

- In process mode the stdio proxy writes each tool step to the trajectory's spool before it answers (`flightdeck.session.FileDraftSpool`), so a step the agent saw survives a crash of the proxy. The write is not fsynced. The gateway fsyncs the spool once, when the trajectory is finished and before the cassette is sealed (docs/ADR/0017-spool-durability.md).
- The spool is in the project's `.flightdeck-local/process` folder, on the project's file system. The perf harness makes its project in the system temporary folder, and the `spool` stage writes there too, so the file system of that folder is the one measured. The in-process harness has no spool.
- The stub's listening socket is created with `IPPROTO_TCP` so that asyncio sets `TCP_NODELAY` on accepted connections. Without it, Nagle's algorithm and delayed acknowledgements add tens of milliseconds to every response, and the floor would measure that instead of HTTP.
- Floors depend on the machine, the OS scheduler and the Python version. Compare overheads, which are taken within one run, rather than floors across machines.
- The commit named in the results is from the history before it was condensed for publication.
- The run before this one (2026-12-20) measured a median tool overhead of 18.1 ms. Every step was fsynced then, which was 11.4 ms of it, and the machine was shared with a mutant run.

## Decision on the missed targets

The targets are not changed. Where the results say `no`, the attribution tables say where the time goes, and these are the reasons it stays.

**Tool channel.** Two costs come from process mode's design (docs/ADR/0003-execution-modes.md) and not from the pipeline:

- `relay_hop`: the proxy is a process between the client and the server, so each call crosses two more pipes and wakes one more process, twice. A relay that does nothing else pays this.
- `ticket` and `hub`: both channels share one step order, which the gateway keeps, so each call waits for one loopback round trip before it is forwarded. Forwarding first and asking later would hide the wait, but the server could then act on a call that has no place in the trajectory. The request goes over one kept-alive connection with a client written for that route (`flightdeck.proxy.TicketLine`), in place of a general HTTP client.

Of the pipeline's own stages, compare `redaction`, which runs on the request and on the response, with the others. The stage table times it on one frame in a tight loop, so the two figures differ.

A long-lived two-way request for the tickets would save the HTTP parsing of each one. It is not used, because uvicorn waits for open requests when it stops, so a connected proxy would keep the gateway from exiting.

**Model channel.** The request crosses two HTTP hops where the floor crosses one. `upstream` is the second hop, and one hop, the floor itself, is already above the 1 ms target on the machine measured. No change inside the gateway can meet the target while the gateway calls the provider over HTTP with the same client. `quota` is two SQLite transactions, which let processes share one provider limit.

**p99.** Both targets are met. The parts are medians, so they would not explain a tail.
