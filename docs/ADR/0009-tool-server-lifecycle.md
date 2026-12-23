# ADR 0009: Tool servers run in process, one per worker, with state reset per trial

Status: accepted, 2026-12-19.

## Context

Every trial needs a tool server that starts from a known state: the subject's SQLite file seeded for the task. The E1 corpus is 744 trajectories and E4a is 576 trials, and the E1 corpus is replayed after every change to the recorder, so a per-trial cost of seconds is paid often. Two ways of giving a trial its server were measured:

- **subprocess**: start the server as `python -m <module>` over stdio, as an MCP client starts a stdio server, with an allow-listed environment;
- **in process**: build the server object in the runner's process and serve it over a `flightdeck_core` memory transport (`flightdeck_core.sdk_bridge.serve`), the path the harness uses.

`uv run python -m flightdeck.runner.spawncost --trials 20` times each from nothing to the first tool result and back to nothing (legacy initialize handshake plus one tool call, one unmeasured warm-up run). Measured on this machine: Linux (WSL2), 6 cores, Python 3.13.18, mcp 2.4.0, with a load average near 12 from other work running at the same time:

| Run | subprocess median | in-process median |
| --- | --- | --- |
| 1 | 2,404 ms | 26 ms |
| 2 | 3,042 ms | 10 ms |

A quieter three-trial run gave 1,701 ms and 11 ms. The subprocess cost is interpreter start-up and imports (the SDK, pydantic, the subject); it is paid again for every trial. The in-process cost is the handshake and one call over memory streams.

## Decision

The harness runs tool servers in process. Each worker in the pool owns one server object per subject, built once and reused (`runner.harness.Worker.server`), and its own copy of the subject's state file under `.flightdeck-local/workers/w<n>/` (since 2026-12-23 in a private folder under `/dev/shm` where that exists: each tool call commits a SQLite transaction, and on a disk a trial spent most of its time waiting for the flush). Before each trial the runner copies the seed state over the worker's file (`runner.trial.seed_state`: stage, remove the journal and WAL files, rename into place), so a trial never sees another trial's writes. Every trial gets a fresh pair of memory transports, a fresh proxy session and a fresh `serve` task over the shared server object.

Subprocess servers remain the path for the stdio proxy (`flightdeck proxy`), where the agent starts the server itself, and for the gate's mutant workers, which must import patched subject code.

## Consequences

- At the medians above, the subprocess route would add 30 to 38 minutes of server start-up alone to one E1 replay and 23 to 29 minutes to E4a with one worker; in process it is under 20 seconds for E1.
- A server object is shared by the trials of one worker in sequence, never concurrently, so it must keep no per-trial state outside the state file. The subjects already keep all state in SQLite (docs/SUBJECTS.md); the shuffle-order test in `tests/runner/test_harness.py` checks that results do not depend on trial order or worker assignment.
- A server crash takes down only the trial's `serve` task; the trial supervisor records it as an infrastructure error and the trial as `errored` (I5).
- The measurement is repeatable with the command above; the numbers here are one machine's and only their ratio is relied on.
