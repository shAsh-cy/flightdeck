# ADR 0018: when a recorded mutant result may be reused

Date: 2026-12-23. Status: accepted.

## Context

`make mutants` is resumable: it skips every (change, strategy) row that `results/mutants.json` already holds. It decided that by the gate's parameters alone (tier, alpha, beta, minimum effect, budget). In a clone, where the results are committed, every row was present, so the command ran nothing and exited 0 whatever the code did. `make full` relied on it, so the claim that the gate has teeth (C2) was checked only when somebody deleted the file.

A full run took 8140 s one row after another, so running it on every `make full` was not an option either. (With this change and worker state in memory it took 245 s on 2026-12-23. `make full` keeps the sample, because on a machine without `/dev/shm` or with fewer cores the run is still long.)

## Decision

**A content key.** `results/mutants.json` carries `content_key`, a hash of everything that can change a row (`flightdeck.gate.content_key`):

- `subjects/src`: the agents, tool servers, tasks, checkers and the simulated model;
- the source of `flightdeck-core` and `flightdeck`, except `flightdeck/report/`;
- `uv.lock`;
- every fault plan in `faultplans/`;
- the baseline corpus, through the manifests of `cassettes/sim`: each holds its trajectory hash and a seal over its own fields;
- the `[gate]` settings (which include the seed), the provider identity (kind, model, competence, extra body) and the trial timeout;
- each change of the tier: its patch, its overrides and the fields a row repeats (kind, subject, description, expected failure, prediction, tier).

Files count by relative path and bytes. Modification times, absolute paths and `__pycache__` do not count, so two checkouts of one commit have the same key.

`flightdeck/report/` is left out because it only reads results. The import-linter contract "flightdeck layers" (`make imports`) forbids the gate, the runner and everything below them to import it. `flightdeck/cli/compose.py`, which builds the worker, may import it and uses it for the curated scenarios only. The scenario a row names is therefore not a measurement: it is read again on every run, like a change's note and miss decision, and editing any of the three does not invalidate a row.

**Reuse only on a match.** `make mutants` keeps the rows of a file whose key matches and runs what is missing. With any other key, or none, it starts over: it empties the results file, removes the changes' recordings under `cassettes/mutants/`, and runs everything. A file written with other gate parameters used to be refused and is now replaced in the same way, because the parameters are part of the key. `make mutants-full` always starts over.

**Several runs at once.** Each run is a subprocess with its own patched copy of `subjects/`, so `--jobs N` runs N of them together; the make targets use all but two processors. A row depends on its change and strategy only, and rows are written in the order of `mutants.toml` and the strategies, so the file is the same for any N. After a failure no new run starts, and the rows of runs under way are kept.

**Worker state in memory.** Most of a trial's time was spent waiting for the disk: each tool call commits a SQLite transaction to a state file that is deleted afterwards. The harness now keeps these files under `/dev/shm` where that exists (docs/ADR/0009-tool-server-lifecycle.md). This applies to every command that runs trials and changes no result.

**`make full` runs a sample.** This changes the scope of `make full`: it ran `mutants`, which in a clone checked nothing, and now runs `mutants-sample`. The sample is run from scratch into `.flightdeck-local/mutant-sample/`, under all three strategies, and every measured field of each row is compared with the committed row. Any difference exits non-zero.

- The draw: each change gets a number from the seeded generator, `uniform("mutant-sample", seed, id)`. In that order, the first three mutants and the first null change are taken.
- The bound: a mutant whose committed rows took more than 300 candidate trials in all is not drawn. A null change has no such bound, because fixed-n always runs its 384 trials.
- The seed is 20261219 unless `SAMPLE_SEED` is given, so `make mutants-sample SAMPLE_SEED=<n>` checks other rows.
- The cost: on 2026-12-23 the sample of the default seed (M12, M15, M16 and N4, 716 candidate trials) took 94 s with two runs at once on the build machine, which other work kept at a load of 7 to 10. No row differed from the committed ones. The time is from the shell.

**Scenario trials.** The gate runs the plans `clean` and `mixed-30`. The curated scenario of a refund that is committed and then times out needs a trial under `tool-timeout_after_commit-30`, so the suite records that trial of M01 after its rows, when the recordings do not hold it. `make scenario-corpus` records it alone. The trial is named in `flightdeck.report.scenarios.CURATED`, and the report stops with an error when a run does not contain what its scenario states.

## Consequences

- Any change to the code above, even a comment, makes the committed results stale, and `make mutants` then runs the whole suite. That is the price of a key that needs no judgement about which lines matter.
- The sample does not check every row. The mutants above the bound (M03, M04, M06, M07, M08, M11 and M17 in the committed results) are checked only by the full suite.
- When the committed results were measured on another tree, the sample says so in a note and still compares: equal rows show that the difference in the tree did not change them. The note alone does not fail the command.
- Starting over removes tracked files under `cassettes/mutants/`. They are rewritten by the run, and `git checkout -- cassettes/mutants results/mutants.json` brings the committed ones back.
- Tier 2 recordings go to `.flightdeck-local/cassettes/mutants-tier2/`. They went to `cassettes/mutants/`, where they would have replaced the published Tier 1 recordings.
