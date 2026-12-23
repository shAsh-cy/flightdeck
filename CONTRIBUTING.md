# Contributing to Flightdeck

Read this before changing anything. It is short on purpose.

## Setup

```
make setup        # uv sync, npm ci, git hooks
make check-fast   # under 60 seconds
make check        # what every change must pass
```

`uv` and Python 3.13 are required. Node 20 or newer for the UI. No Docker, no root.

## Layout

| Path | What | Depends on |
|---|---|---|
| `packages/core` | `flightdeck-core`: frames, MCP framing for both eras, transports, the stage pipeline, the `Interceptor` protocol | nothing in this repository |
| `packages/flightdeck` | `flightdeck`: cassettes, redaction, faults, session, gateway, proxy, providers, quota, runner, stats, gate, report, CLI | `flightdeck-core` |
| `subjects` | `flightdeck-subjects`: tool servers, agents, tasks, checkers, the simulated model | MCP SDK, httpx, standard library; LangGraph for the `graph` agent (the `langgraph` extra, installed by `make setup`) |
| `ui` | static site (React, TypeScript, Vite) | `schemas/`, `site/data/` |

Inside `flightdeck` the layers are, top to bottom: `cli`, `report`, `gate`, `runner`, `gateway | proxy`, `session`, `faults | cassette`, `providers | quota | redaction`, `canonical`, `contracts`. A module may import only from layers below it. `stats` imports nothing from Flightdeck. `make imports` enforces all of this.

## Contracts

These files are contracts. Change them only on `main`, together with their schemas and docs:

- `packages/core/src/flightdeck_core/types.py`
- `packages/flightdeck/src/flightdeck/contracts/`
- `subjects/src/flightdeck_subjects/contracts.py`
- `schemas/` and `ui/src/generated/` (both written by `make schemas`)
- `docs/contracts/`
- dependency files (`pyproject.toml` files, `uv.lock`, `ui/package.json`, `ui/package-lock.json`) and the `Makefile`

## Design rules

- **Small units.** Classes have one reason to change. Functions stay under 40 lines (`scripts/check_function_length.py`) and under cyclomatic complexity 10 (ruff `C901`, `PLR`).
- **Seams are Protocols.** Ports are `typing.Protocol`s; adapters are small classes with constructor injection. Composition over inheritance; no inheritance deeper than one level outside exception hierarchies.
- **Composition in one place.** Adapters are constructed and wired only in `flightdeck/cli/compose.py`.
- **No module-level mutable state.** Values are frozen, slotted msgspec Structs or dataclasses.
- **No boolean flag parameters that switch behaviour.** Write two functions or pass a strategy object (ruff `FBT`).
- **One home per concern.** Canonical JSON, hashing, seeds and time live in `flightdeck/canonical/`. Redaction lives in `flightdeck/redaction/`. Quota accounting lives in `flightdeck/quota/`. Nothing else serialises for hashing, draws randomness or reads a clock.
- **Determinism.** Every random choice comes from `flightdeck.canonical.seeds.uniform(...)` with explicit coordinates. No `random`, no `time.time()` in libraries, tool servers or replay. Time comes from a `Clock`.
- **Errors.** Each package has a typed exception hierarchy (`flightdeck.contracts.errors`). Catch `Exception` only at process boundaries, log it with context and turn it into an exit code or an `errored` trial.
- **Types.** `mypy --strict` and TypeScript `strict`. No `Any`/`any` without a comment naming the reason.
- **Hot paths** (frame parsing, normalisation, hashing, cassette lookup) parse once, avoid re-serialising and have microbenchmarks.
- **UI styles.** Colours, type, spacing and motion come only from `ui/src/design/tokens.css` and `motion.ts`; each view keeps its CSS beside it. Canvas code uses `design/useCanvas.ts`. The look is described in `ui/DESIGN_BRIEF.md`.
- **React.** Hooks only where state or effects are real. No `useEffect` for derived data, no memoisation without a measured reason, no context for data passed one level down. Recorded content is always rendered as text; `dangerouslySetInnerHTML` is banned by lint.
- **Comments** explain why, not what. No commented-out code. No TODO without an entry in `docs/STATUS.md`.

## Tests

- Deterministic and offline. A test that opens a non-loopback socket fails (`conftest.py` installs an audit hook).
- Coverage at least 80% line and 80% branch per package (Python and UI), earned by tests that assert behaviour. Tests that only import modules do not count.
- Invariants I1 to I10 (docs/DESIGN.md) have Hypothesis property tests.
- Mark tests that take more than about a second `@pytest.mark.slow`; real-process tests `@pytest.mark.e2e`.
- Tests live next to their package: `packages/core/tests`, `packages/flightdeck/tests/<module>/`, `subjects/tests`, `tests/e2e`.
- Duplication under 3% in production code (`make dup`).

## Public text

README, docs, commit messages, comments and UI copy are plain and factual: no em dashes, no emojis, no marketing words, no attribution lines. `scripts/check_text.py` runs in `make lint` and the pre-commit hook.

## Commits

- Linear history. One logical change per commit; commit often.
- Subject `area: imperative summary`, at most 72 characters, no trailing period. Body wrapped at 72, explaining why.
- The tracked `commit-msg` hook enforces the format and rejects trailers and banned text.
- Never commit in the same command chain as tests or checks: run the checks, read the result, then commit.
- Never commit secrets, local-only files, model weights, or anything over 1 MB outside `cassettes/**/blobs/`.

## Numbers

Every number in public text is produced by a command in this repository and written under `results/` or `site/data/`. If a target is missed, `docs/STATUS.md` says so with the measured value. An experiment that was not run says "not run" and gives the command.
