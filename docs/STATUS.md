# Status

Phase: 2 (integration). Workstreams W1 to W9, the e2e harness, the mutant set and the head-to-head are merged. Phase 0 contracts are tagged `phase0`; the mutant predictions are tagged `e2-predictions`. Updated by the lead and by `scripts/status_gate.py` every time a gate runs.

## Gates

<!-- GATES:BEGIN -->
| Gate | Result | Seconds | Commit | When (UTC) |
|---|---|---|---|---|
| check | pass | 247 | e102db8 | 2026-12-20 01:49 |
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
- Fixed during integration, recorded here because earlier runs were affected: worker state folders were shared between processes on one machine (fixed in 2844e9b), and the trial bound was a fixed 600 s, too short for the local model on this CPU (now `trial_timeout_s` per provider).

## Open TODOs

None.

## Workstreams

The runner, statistics, gate and report work (one workstream in the original plan) was split into three so each fits one owner: W6 runner, run store and CLI; W8 statistics and gate; W9 reports, scenarios and the perf harness. All nine are merged into main.

## Next steps

Finish the Tier 1 mutant run and `docs/MUTANTS.md`, run `make perf`, generate the report and site data, then Phase 3: reviews, the UI review loop, the soak run and a fresh-clone `make full`.
