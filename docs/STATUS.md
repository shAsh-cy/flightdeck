# Status

Phase: 0 (contracts). Updated by the lead and by `scripts/status_gate.py` every time a gate runs.

## Gates

<!-- GATES:BEGIN -->
| Gate | Result | Seconds | Commit | When (UTC) |
|---|---|---|---|---|
| check | pass | 19 | 5ffc52c | 2026-12-19 20:58 |
| check-fast | pass | 15 | none | 2026-12-19 20:51 |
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

- `.github/workflows/ci.yml` and `.github/actions/flightdeck-gate/action.yml`: run only after the owner pushes.

## P1 and P2 not done

All P1 and P2 items are open in Phase 0.

## Known issues

None.

## Open TODOs

None.

## Next steps

Phase 1: parallel workstreams W1 to W7.
