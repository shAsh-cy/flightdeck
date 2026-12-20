# ADR 0003: Two execution modes over one pipeline

Status: accepted, 2026-12-19.

## Context

The mutant suite and the gate need thousands of trials. Spawning an agent process, a proxy process and a tool server process per trial costs hundreds of milliseconds each (measured in Phase 2 and recorded in ADR 0009) and would make `make full` take hours. Users, on the other hand, run Flightdeck in front of their own agent and servers as separate processes.

## Decision

- **In-process harness**: the runner runs the agent coroutine, both pipelines, the simulated model and long-lived tool server instances in one asyncio loop. Dependencies are injected through the agent's configuration only (an httpx transport bound to the gateway ASGI app, an MCP transport bound to the tool pipeline). Messages travel as bytes, so framing, redaction, keys and recording are the production code paths.
- **Process mode**: `flightdeck gateway` and `flightdeck proxy -- <command>` run as separate processes; the proxy wraps the tool server subprocess and uses the gateway's hub endpoints for the trajectory's step order, cassette and fault decisions, so both channels share one hash chain.

## Consequences

- Both modes are tested: the harness by unit and integration tests and the mutant suite, process mode by `tests/e2e/`.
- Agents accept an injected transport and sleep function. Both default to the real thing.

## Addendum, 2026-12-20: what the end-to-end tests showed

- Without faults, process mode and the in-process harness write byte-identical step records and the same trajectory hash for the same task, seed and plan (tests/e2e/test_process_mode.py).
- Under faults that take virtual time (timeouts, latency), they do not agree on `vt_ms`. In process mode the agent backs off on the wall clock, and the proxy's injected delays are not shared with the gateway's clock, so virtual time stays at 0 where the in-process harness records 30500 ms. Each mode replays its own recordings exactly; a recording made in one mode under such faults does not strictly replay in the other. The gate and every published number use the in-process harness. Sharing one virtual clock across the processes is left open.
- A gateway process hosts one trajectory at a time.
