# Status

Phase: 2 (integration). Workstreams W1 to W9, the e2e harness, the mutant set and the head-to-head are merged. Phase 0 contracts are tagged `phase0`; the mutant predictions are tagged `e2-predictions`. Updated by the lead and by `scripts/status_gate.py` every time a gate runs.

## Gates

<!-- GATES:BEGIN -->
| Gate | Result | Seconds | Commit | When (UTC) |
|---|---|---|---|---|
| check | pass | 453 | 0a9e51c | 2026-12-20 03:52 |
| check-fast | pass | 19 | e85246f | 2026-12-19 21:07 |
<!-- GATES:END -->

## Claims

| Claim | Measured value | Command |
|---|---|---|
| C1 replay is sound and free | 744 of 744 trajectories replayed exactly, 0 model tokens, 0 tool side effects, simulated model (`results/replay-fidelity.json`). Masking audit: in progress with the Tier 1 mutant run. | `flightdeck replay --corpus sim --all --json` |
| C2 the gate has teeth at a stated cost | Tier 1 mutant run in progress. Monte Carlo of the decision rule: verdict pass (`results/stats-validation.json`). | `make mutants`, `make stats-validate` |
| C3 reliability is reported honestly | not run on a real model; local-model smoke run in progress | `make exp-local`, `make exp-groq MODEL=...` |

## Missed targets

None measured yet; `make perf` has not run on this commit.

## Unexercised

- `.github/workflows/ci.yml` and `.github/actions/flightdeck-gate/action.yml`: run only after the owner pushes (docs/PUBLISHING.md).
- Hosted providers (`make exp-groq`): tested against a local fake of the OpenAI-compatible API only; no hosted key is used during the build.

## P1 and P2 not done

- P1: the MCP Streamable HTTP transport for the proxy is not built; only stdio is proxied.
- P1: the LangGraph subject is not built.
- P1: streaming (SSE) on the model channel is not built. The gateway answers a request with `"stream": true` with HTTP 400, code `stream_not_supported`.
- P1: the LLM judge labeller is not built. `flightdeck judge-agreement` (Cohen's kappa against at least 30 owner labels) and the labelling view are built; a command that produces the judge's labels with the local model is not.
- P2: forking a trajectory at a step from the UI is not built.

## Known issues

- Process mode (gateway plus proxy) and the in-process harness give different virtual times under timeout and latency faults (docs/ADR/0003-execution-modes.md, addendum).
- Logs are not redacted. The gate worker and `flightdeck proxy` write warnings and errors to stderr with exception text that has not passed through the redactor; cassettes, results and site data are redacted and scanned. Low: the subjects carry no secrets, and the logs are not committed.
- `flightdeck.toml` is trusted input. A change to it can add upstream hosts to the allow-list or point `api_key_env` at another variable; review it like code (docs/THREAT_MODEL.md).
- Known redaction misses, found by the security review: a 48-character hex string, a secret split by dots into short segments, and an `sk-` key shorter than the pattern requires. The corpus is synthetic and carries none.
- In replay-then-live the shadow run of the replayed prefix sends the redacted request bytes to the live tool server, not the agent's original bytes. The subjects' tool requests contain nothing redaction changes (docs/ADR/0003-execution-modes.md, addendum). Shadow mismatches are counted per trial and logged, and are not yet part of `TrialResult`.
- An agent that exits without declaring a final status is scored errored (excluded) instead of fail. The `loop` agents always return a final status, so gate runs on the subjects are unaffected; an external agent in process mode is.
- Statistics, low: the task-level bootstrap for pass^k undercovers with only 24 tasks, so its 95% intervals are somewhat narrower than nominal; the gate's sampling within a round is without replacement, which the error bounds treat as with replacement (docs/ADR/0012-gate-tests.md, addendum of 2026-12-20); and the Monte Carlo draws up to 400 pairs where the default corpus has 384 keys.
- Fixed during integration, recorded here because earlier runs were affected: worker state folders were shared between processes on one machine (fixed in 2844e9b), and the trial bound was a fixed 600 s, too short for the local model on this CPU (now `trial_timeout_s` per provider).

## Open TODOs

None.

## Workstreams

The runner, statistics, gate and report work (one workstream in the original plan) was split into three so each fits one owner: W6 runner, run store and CLI; W8 statistics and gate; W9 reports, scenarios and the perf harness. All nine are merged into main.

## Next steps

Finish the Tier 1 mutant run and `docs/MUTANTS.md`, run `make perf`, generate the report and site data, then Phase 3: reviews, the UI review loop, the soak run and a fresh-clone `make full`.
