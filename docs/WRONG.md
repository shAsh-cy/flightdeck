# What went wrong

A running record of mistakes found during the build: wrong predictions, bugs the harness caught in Flightdeck itself, and targets that had to move. Each entry says what was learned.

1. **Fault coordinates keyed on the global step index would have broken pairing.** The first design drew faults from (plan, seed, ..., step, attempt) with the global step index. One extra model call anywhere earlier shifts every later fault, so baseline and candidate would face different faults at the same logical call. Changed to a per-target ordinal (ADR 0004). Learned: pairing needs coordinates that are stable under unrelated changes.
2. **Canonical JSON accepted Python sets.** msgspec encodes a set as an array in iteration order, which differs between processes, so a hash over it would not be stable. The seed test for unsupported types caught it; canonical JSON now accepts only JSON types. Learned: test the rejection paths of a hashing function, not only the happy path.
3. **Redaction could not be an ordinary stage.** The interceptor contract has no "modify the request" decision, and redacting only what is written would let record and replay disagree for agents that echo values. Redaction became a pipeline-level view (ADR 0002).
4. **TypeScript 7 could not be used.** typescript-eslint does not accept it yet; pinned 6.0 (ADR 0007).
