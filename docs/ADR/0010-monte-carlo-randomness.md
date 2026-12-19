# ADR 0010: Randomness in the statistics module

Status: accepted, 2026-12-19.

## Context

Every random choice must come from an explicit seed through a counter-based function. `flightdeck.stats` must import nothing from Flightdeck, so it cannot use `flightdeck.canonical.seeds`. The Monte Carlo validation needs at least 100,000 streams per cell, which is too slow without vectorisation.

## Decision

`flightdeck.stats` uses numpy's `Generator(Philox(key=...))`. Philox is a counter-based generator: the key is derived from the master seed and the cell or resample coordinates, and no global state is used. The bootstrap uses the same construction.

## Consequences

numpy is a runtime dependency of `flightdeck`. Results are reproducible for a given numpy major version; the version is recorded in ADR 0001.
