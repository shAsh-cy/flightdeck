# Performance

How Flightdeck's overhead is measured (docs/EXPERIMENTS.md, E5), the targets, and the latest results. The results block below is rewritten by the harness; do not edit it by hand.

## Method

Two floors are measured for real, each against a server in its own subprocess that answers with fixed content, so a floor measures transport and framing rather than work:

- **Tool floor.** An MCP SDK client (`mcp.Client` with `StdioServerParameters`) calls the one tool of an MCP SDK server (`mcp.server.mcpserver.MCPServer`) over stdio.
- **Model floor.** httpx posts a chat completion request to an OpenAI-compatible stub (Starlette) served by uvicorn on 127.0.0.1.

Through Flightdeck, the same round trips run with the tool server wrapped by `flightdeck proxy` and the stub behind the gateway, in record mode, so every stage runs. Overhead is the through-Flightdeck latency minus the floor measured in the same run. The stage breakdown times each pipeline stage on its own (framing, normalise and hash, redaction, cassette lookup or write, fault decision, forward) on a representative `tools/call` frame.

Each run starts a fresh server subprocess, sends 200 untimed round trips to warm up, then times 2000 round trips with `time.perf_counter_ns` and keeps their p50 and p99 (nearest rank). There are five runs; each metric is reported as the median across runs with the minimum and maximum. The machine (CPU model, logical CPUs, memory, OS, Python) and the commit are recorded with the results; a commit ending in `-dirty` means the working tree had uncommitted changes to tracked files.

Commands:

- `make perf` runs five runs, writes `results/perf.json` and rewrites the block below.
- `make perf-smoke` does one short run and writes nothing.

The through-Flightdeck probes and the stage timers are registered in `packages/flightdeck/src/flightdeck/report/perf_registry.py`. Until they are, the overhead rows and the stage breakdown read "not run".

## Targets

From E5, unchanged:

- p50 overhead at most 1 ms or 10% of the floor, whichever is larger.
- p99 overhead at most 3 times the p50 overhead.

A target is revised only with the measurement that justifies it, recorded in this file before any optimisation.

## Results

<!-- PERF:BEGIN -->
Machine: AMD Ryzen 7 7840HS w/ Radeon 780M Graphics, 6 logical CPUs, 11.7 GiB memory, Linux 6.6.87.2-microsoft-standard-WSL2 x86_64, Python 3.13.18. Commit: f1210194244c. Runs: 5.
Command: `python -m flightdeck.report.perf --runs 5 --out results/perf.json`.

| Metric | Median | Min | Max | Target | Met |
|---|---|---|---|---|---|
| MCP stdio round trip, SDK client to SDK server (floor), p50 | 2.726 ms | 2.112 ms | 3.037 ms | none (floor) | n/a |
| MCP stdio round trip, SDK client to SDK server (floor), p99 | 5.420 ms | 4.121 ms | 12.793 ms | none (floor) | n/a |
| HTTP round trip, httpx to an OpenAI-compatible stub (floor), p50 | 1.987 ms | 1.823 ms | 3.097 ms | none (floor) | n/a |
| HTTP round trip, httpx to an OpenAI-compatible stub (floor), p99 | 3.998 ms | 3.553 ms | 61.913 ms | none (floor) | n/a |
| MCP stdio round trip, SDK client to SDK server, overhead through Flightdeck | not run | | | at most 1 ms or 10% of the floor, whichever is larger | |
| HTTP round trip, httpx to an OpenAI-compatible stub, overhead through Flightdeck | not run | | | at most 1 ms or 10% of the floor, whichever is larger | |

Stage breakdown: not run (no stage probes are registered in report/perf_registry.py).
<!-- PERF:END -->

## Notes

- The stub's listening socket is created with `IPPROTO_TCP` so that asyncio sets `TCP_NODELAY` on accepted connections. Without it, Nagle's algorithm and delayed acknowledgements add tens of milliseconds to every response, and the floor would measure that instead of HTTP.
- Floors depend on the machine, the OS scheduler and the Python version. Compare overheads, which are taken within one run, rather than floors across machines.
- The results above were measured under WSL2 while other processes shared the CPU; the spread between the minimum and maximum p99 shows it. The medians are the figures to quote.
