# Performance

How Flightdeck's overhead is measured (docs/EXPERIMENTS.md, E5), the targets, and the latest results. The results block below is rewritten by the harness; do not edit it by hand.

## Method

Two floors are measured for real, each against a server in its own subprocess that answers with fixed content, so a floor measures transport and framing rather than work:

- **Tool floor.** An MCP SDK client (`mcp.Client` with `StdioServerParameters`) calls the one tool of an MCP SDK server (`mcp.server.mcpserver.MCPServer`) over stdio.
- **Model floor.** httpx posts a chat completion request to an OpenAI-compatible stub (Starlette) served by uvicorn on 127.0.0.1.

Through Flightdeck, the same round trips run with the tool server wrapped by `flightdeck proxy` and the stub behind the gateway, in record mode, so every stage runs. Overhead is the through-Flightdeck latency minus the floor measured in the same run. The stage breakdown times each pipeline stage on its own (framing, normalise and hash, redaction, cassette lookup or write, fault decision, forward) on a representative `tools/call` frame.

- **Hosted trajectory.** Each run makes a throwaway project with the repository's configuration, a provider `perf-stub` pointing at the floor's stub, and a salt outside the project, then starts `flightdeck gateway --task refunds-01` (process mode, record, plan `clean`) with that provider. The gateway is the one users run, served by uvicorn on 127.0.0.1.
- **Model through Flightdeck.** httpx posts the floor's request to the trajectory's `model_base_url`. The model pipeline runs policy, redaction, the cassette record stage, the fault stage and the OpenAI-compatible provider, which forwards to the stub.
- **Tool through Flightdeck.** The SDK client starts `flightdeck proxy --hub <hub> --token <token> -- python -m flightdeck.report.perf_servers mcp` with the project's configuration. The proxy runs the tool pipeline in process mode: a step ticket from the hub over loopback HTTP, redaction, the cassette record stage appending the step to the trajectory's spool file, the fault stage, then the server.
- **Stages** (`report/perf_stages.py`): framing is `classify` and `frame_from_info`; normalise and hash is `key_of`; redaction is the redactor on a frame with nothing to redact; cassette is the record stage's write (one draft appended to the writer); fault decision is the seeded schedule under `mixed-30`; forward is `TransportUpstream.forward` to an echo server over in-memory transports, awaited on the harness's event loop; spool is `FileDraftSpool.append`, one draft written to a spool file in the system temporary folder and fsynced, as the stdio proxy does for every tool step in process mode before it answers.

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
Machine: AMD Ryzen 7 7840HS w/ Radeon 780M Graphics, 6 logical CPUs, 11.7 GiB memory, Linux 6.6.87.2-microsoft-standard-WSL2 x86_64, Python 3.13.18. Commit: 6cd7d2673471. Runs: 5.
Command: `python -m flightdeck.report.perf --runs 5 --out results/perf.json`.

| Metric | Median | Min | Max | Target | Met |
|---|---|---|---|---|---|
| MCP stdio round trip, SDK client to SDK server (floor), p50 | 2.592 ms | 2.128 ms | 3.234 ms | none (floor) | n/a |
| MCP stdio round trip, SDK client to SDK server (floor), p99 | 9.778 ms | 4.123 ms | 14.912 ms | none (floor) | n/a |
| MCP stdio round trip, SDK client to SDK server, overhead through Flightdeck, p50 | 18.144 ms | 14.949 ms | 19.839 ms | at most 1 ms or 10% of the floor, whichever is larger | no |
| MCP stdio round trip, SDK client to SDK server, overhead through Flightdeck, p99 | 59.484 ms | 43.599 ms | 174.977 ms | at most 3 times the p50 overhead | no |
| HTTP round trip, httpx to an OpenAI-compatible stub (floor), p50 | 1.525 ms | 1.370 ms | 1.802 ms | none (floor) | n/a |
| HTTP round trip, httpx to an OpenAI-compatible stub (floor), p99 | 4.602 ms | 3.042 ms | 6.397 ms | none (floor) | n/a |
| HTTP round trip, httpx to an OpenAI-compatible stub, overhead through Flightdeck, p50 | 3.357 ms | 2.635 ms | 4.137 ms | at most 1 ms or 10% of the floor, whichever is larger | no |
| HTTP round trip, httpx to an OpenAI-compatible stub, overhead through Flightdeck, p99 | 17.756 ms | 6.383 ms | 87.745 ms | at most 3 times the p50 overhead | no |

| Stage | Median per call |
|---|---|
| framing | 2.03 us |
| normalise_hash | 7.54 us |
| redaction | 10.58 us |
| cassette | 1.13 us |
| fault_decision | 44.52 us |
| forward | 21.03 us |
| spool | 11371.57 us |
<!-- PERF:END -->

## Notes

- In process mode the stdio proxy fsyncs each tool step to the trajectory's spool before it answers (`flightdeck.session.FileDraftSpool`), so a step the agent saw is never lost. The `spool` stage times that write. Its cost is the file system's fsync, which differs by orders of magnitude between machines, and it is part of the tool overhead through Flightdeck.
- The stub's listening socket is created with `IPPROTO_TCP` so that asyncio sets `TCP_NODELAY` on accepted connections. Without it, Nagle's algorithm and delayed acknowledgements add tens of milliseconds to every response, and the floor would measure that instead of HTTP.
- Floors depend on the machine, the OS scheduler and the Python version. Compare overheads, which are taken within one run, rather than floors across machines.
- The results above were measured under WSL2 while other processes shared the CPU; the spread between the minimum and maximum p99 shows it. The medians are the figures to quote.
- The p50 targets are missed on both channels in the results above (on 6 cores with a mutant run in progress; the load average, 3 to 7, was read from `uptime` during the run and is not recorded in `results/perf.json`). Measured: on the tool channel the spool fsync is 11.4 ms of the 18.1 ms median overhead and the other six stages together are under 0.1 ms. The remaining 6.7 ms is not attributed by any timer; process mode adds a second stdio hop through the proxy process (whose own floor is the 2.6 ms above) and a hub step ticket over loopback HTTP per step, and these are the likely cost, not a measured one. On the model channel the request crosses two HTTP hops (agent to gateway, gateway to upstream) where the floor crosses one, and one hop's floor on this machine is 1.5 ms, above the 1 ms target by itself. The p99 misses are not attributed: no stage records a p99. The targets are unchanged (see Targets); a design that meets them would need an in-process transport or an fsync policy other than one per step, and neither is built.
