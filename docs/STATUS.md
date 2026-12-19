# Status

Phase: 1 (parallel workstreams). Phase 0 contracts are tagged `phase0`. Updated by the lead and by `scripts/status_gate.py` every time a gate runs.

## Gates

<!-- GATES:BEGIN -->
| Gate | Result | Seconds | Commit | When (UTC) |
|---|---|---|---|---|
| check | fail | 290 | 88e0cfa | 2026-12-19 22:14 |
| check-fast | pass | 19 | e85246f | 2026-12-19 21:07 |
<!-- GATES:END -->

## Claims

| Claim | Measured value | Command |
|---|---|---|
| C1 replay is sound and free | not run | `flightdeck replay --corpus sim --all --json` |
| C2 the gate has teeth at a stated cost | not run | `make mutants` |
| C3 reliability is reported honestly | not run | `make exp-local`, `make exp-groq MODEL=...` |

## Missed targets

None measured yet.

## Unexercised

- `.github/workflows/ci.yml` and `.github/actions/flightdeck-gate/action.yml`: run only after the owner pushes (docs/PUBLISHING.md).

## P1 and P2 not done

All P1 and P2 items are open in Phase 0.

## Known issues

None.

## Open TODOs

None.

## Workstreams

The runner, statistics, gate and report work (one workstream in the original plan) was split into three so each fits one owner: W6 runner, run store and CLI; W8 statistics and gate; W9 reports, scenarios and the perf harness.

| Id | Scope | State |
|---|---|---|
| W1 | proxy core: framing, eras, transports, pipeline, SDK bridge, conformance | in progress |
| W2 | cassettes, normalisation, redaction, scanner, trajectory session | in progress |
| W3 | fault plans, schedule, operators, renderers; simulated model | in progress |
| W4 | model gateway, providers, quota ledger, stdio proxy | in progress |
| W5 | tool servers, loop agent, 24 tasks, checkers, suite | in progress |
| W6 | runner, run store, gate executor, CLI | in progress |
| W7 | UI | in progress |
| W8 | statistics, Monte Carlo validation, gate strategies, mutant runner | in progress |
| W9 | alignment, narration, scenarios, site data, README block, perf harness | in progress |

## Next steps

Phase 2: integrate W1 to W9 one at a time, then the e2e harness, the corpus, mutants, statistics validation, perf and the report.
