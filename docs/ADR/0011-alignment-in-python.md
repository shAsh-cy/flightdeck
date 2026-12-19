# ADR 0011: Trajectory alignment and narration are computed once, in Python

Status: accepted, 2026-12-19.

The diff view aligns two trajectories by request key and narrates the divergence. `flightdeck diff` needs the same alignment in the terminal. Implementing the sequence diff twice (Python and TypeScript) would duplicate logic across the codebase. The alignment (an LCS over request keys, unit-tested) and the narration are computed in `flightdeck.report` and shipped in each scenario file; the UI renders them. Narration is generated from the aligned data by templates, never written per scenario.
