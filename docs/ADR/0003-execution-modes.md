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

## Addendum, 2026-12-20: replay-then-live and notifications

Under replay-then-live an unchanged agent scored `fail` on the refunds tasks. The cassette stage forwards a recorded notification (`notifications/initialized`), because a live tool server needs it if the trial branches later. The forward passed through the metered upstream and counted as a tool forward, so the runner took the trial for a branch: it ran the checker against the seed state, where none of the replayed tool calls had run, and wrote a branch cassette with no steps.

- A frame without a response (a notification or an unknown frame) never starts a branch, matched or not. It is forwarded and kept in the prefix, so a later branch still contains it.
- The runner decides whether a trial branched by watching the cassette stage (`runner.observe.StepWatch`): a branch is the stage forwarding a request. Without one the recorded outcome and trajectory hash are the trial's, and no branch cassette is written.
- `tool_forwards` and `model_forwards` count requests only.

## Addendum, 2026-12-20: replay-then-live needs the recording's model settings

Replay-then-live serves the baseline's recorded model responses until the candidate's first miss. The gate executor started it whenever a baseline cassette existed, without the provider check that strict replay (`replay_clean`) makes, so a candidate run with other provider settings (another model, `competence`, `extra_body`) reproduced the baseline's requests, was served the baseline model's answers and inherited the baseline's outcome. The executor now uses replay-then-live only when the manifest's `provider` (`name@<12 hex digest>` of the response-shaping settings) and `model` equal the run's; otherwise the trial is recorded live into the agent's branch corpus.

The same holds for stored outcomes. The gate reuses a stored pass or fail for an agent and key at no cost, and the run store filtered only on the agent's code identity and the key, so `flightdeck gate --provider local` paired the simulated model's stored baseline outcomes with the local model's candidate outcomes. `SqliteRunStore.recorded` now also requires the run's model and provider to match. Runs created by the CLI store the provider's name, and a baseline imported from manifests stores the identity with its digest; the identity is matched exactly, the name by name. Two runs under one provider name with different response-shaping settings are therefore still not told apart by the store; strict replay and replay-then-live tell them apart through the manifest.

## Addendum, 2026-12-20: shadow execution of the replayed prefix

In a replay-then-live branch the cassette stage had answered every tool call of the replayed prefix from the recording, so the live tool server never ran them. The live suffix, and the checker after it, saw the seed state without the prefix's side effects: a candidate that branched after a replayed `issue_refund` found no refund and failed the checker. Restarting the trial live from the first step would discard the replayed prefix that replay-then-live exists to reuse, and would not continue from the missed step.

Decision: shadow execution (`runner/shadow.py`). In replay-then-live, every tool request the cassette stage answers is also sent to the live tool server, and the live response is dropped; the agent gets the recorded response, so what it sees is unchanged. A request whose recorded step carries a pre-commit fault (`timeout_before_commit`, `rate_limit`, `server_error`: the operators of the tool channel's fail table, docs/FAULTS.md column "pre") never reached the server when recorded and is not sent. A step with a post-commit fault (`timeout_after_commit`, `malformed`, `truncate`, `drop_cursor`, `schema_drift`, `stale_read`, `latency`) was executed and is sent. Notifications are forwarded by the pipeline itself, as before, so the server also completes the MCP handshake.

- Shadow requests go straight to the tool upstream, beside the pipeline: they are not steps of the branch cassette, not counted as forwards and cannot start a branch.
- The tool servers keep their clock in their state and advance it per call (I7), so replaying the request sequence rebuilds the state the recording left, whenever the branch starts.
- A live answer to a step recorded without faults is compared, after redaction, with the recorded response. A difference does not fail the trial; it is counted in `TrialIncidents.shadow_mismatches` and logged as a warning by `flightdeck.runner.shadow`. Over the committed corpus (four tasks, two trials, `clean` and `mixed-30`) the count is 0 (`tests/runner/test_real_branches.py`).
- Strict replay is unchanged: its upstream refuses requests and it has no shadow stage, so it runs nothing on a tool server (C1).
- The shadow request carries the redacted request bytes the stages see, not the agent's original bytes. Tool requests of the subjects contain nothing the rules redact; an agent that sends a secret to a tool would have the redacted form executed in the prefix.

## Addendum, 2026-12-20: a trial that never misses but ends early

A replay-then-live trial that never misses takes the recorded outcome only when the agent made every recorded exchange, in order, and ended with the recorded final status: the same check strict replay applies (`replay_mismatch`). Before this, a candidate that stopped before the end of the recording (a lower call limit, giving up instead of retrying) never went live and was scored with the baseline's outcome. Now such a trial is scored like a branch: the checker reads the live tool server's state, which the shadow run of the served prefix left, and the trial's own final status is used. No model or tool request is forwarded, so it costs no tokens. Strict replay is unchanged: there the same case is a divergence.

## Addendum, 2026-12-23: every trial leaves the steps it took

A replay-then-live trial that stopped inside the replayed prefix wrote a cassette with no steps and the genesis hash as its trajectory hash: the cassette stage handed the prefix to the writer only when the trial went live. A trial that crashed or timed out wrote no cassette at all. Both are failures the gate counts, and neither could be shown.

- The replay-then-live stage now hands every step to the writer as it happens. The writer writes nothing until it is finished, so a trial that turns out to be the recording itself still leaves no branch.
- A trial that ends without a final status (the agent raised, timed out, or a dependency failed) writes the steps it took. Its manifest carries the outcome with its `error`, and an empty `final_state_digest`, because the checker did not run. A trial that sent nothing writes nothing.
- A request that was never answered is a step without a response. Such a step cannot be served, so strict replay diverges there and replay-then-live goes live there.
- Strict replay matches a recorded crash only when the agent raises the same exception after the same steps. A recording that `errored` never matches.
- If the cassette of an unfinished trial cannot be written, the outcome stands and the reason is logged.
- `branch_step` in a branch's manifest is the step of the first request that went live, and null when none did.
- Process mode is unchanged: there a trajectory without a final status leaves only the proxy's spool.
