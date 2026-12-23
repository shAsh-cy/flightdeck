# Mutants

The injected regressions and null changes behind claim C2 (docs/EXPERIMENTS.md, E2), how the gate decided each, and a decision for every miss. Values are from `results/mutants.json`, written by `flightdeck gate --mutants --tier 1` (`make mutants`). The changes, their patches and the predictions written before Tier 1 ran are in `mutants/mutants.toml` and `mutants/patches/`; the predictions are in the commit `mutants: add the mutant and null changes with their predictions`, which comes before `results: add the Tier 1 mutant run with a decision per miss`. They were last changed on 2026-12-19, and the Tier 1 run below is from 2026-12-20. The history was condensed for publication, so the order of the two commits states this but does not prove it. Commit ids quoted below for runs before 2026-12-23 are from the earlier history and do not resolve in this repository.

## The run

Tier 1: the simulated model (simulated model, not a measurement of any LLM), every harness-level mutant (15) and every null change (5), under the three strategies: fixed-n (8 trials per task and gate fault plan, 384 in all), sequential (docs/ADR/0012-gate-tests.md) and sequential with impact selection. Gate parameters: alpha 0.05, beta 0.20, minimum effect 0.20, budget 400 candidate trials. Run from scratch on 2026-12-23 with `make mutants-full`, in 245 s with 4 runs at once on a 6-core machine (from the shell; `results/mutants.json` does not record it). Every decision, trial count and token count equals that of the run of 2026-12-20, which took 8140 s one row after another. M09 and M10 change prompts, which the simulated model does not read, so they are Tier 2 only (`make mutants-local`, not run).

Tokens are the simulated model's estimated tokens. A candidate trial that replays from the recording without going live spends none, which is why some rows show 0 tokens.

| Strategy | Mutants detected | Null changes flagged | Inconclusive | Candidate trials | Tokens | Median tokens per decision | Masked changes |
|---|---|---|---|---|---|---|---|
| fixed-n | 11 of 15 | 0 of 5 | 0 | 5051 | 2036246 | 6923.5 | 0 |
| sequential | 10 of 15 | 0 of 5 | 0 | 885 | 381344 | 2792 | 0 |
| sequential-impact | 10 of 15 | 0 of 5 | 0 | 378 | 364118 | 3352 | 0 |

No null change was flagged by any strategy. No change was masked where a masking audit ran. Only impact selection passes tasks on replay alone, and its audit covers only the tasks that replayed clean, so at most 16 of its 20 runs audited anything: M03, M04, M16 and N5 had no task replayed clean. `results/mutants.json` does not record how many audit trials each run made. Under fixed-n and sequential every candidate trial is scored, so the column is false by construction.

This is the second Tier 1 run. The first, at commit 0a9e51c, passed M11 under every strategy with no candidate tokens, and passed M04 under both sequential strategies. Those passes came from a defect, not from the gate's resolution: in replay-then-live a candidate that stopped before the end of the recording, having sent only requests the recording had, was given the baseline's outcome (docs/WRONG.md, entry 19). After the fix (cbc9577) both are detected by every strategy. The first run's results were discarded.

## Every row

"Prediction held" compares the decision with the one prediction per change in `mutants/mutants.toml`, scored against every strategy. The notes written with it give expectations per strategy as well; the one that differs from the prediction field is M08 under fixed-n (below). "Tasks replayed clean" counts tasks that impact selection proved unaffected on their recorded paths, at no cost.

| Change | Kind | Description | Strategy | Decision | Trials | Tokens | Tasks replayed clean | Masked | Prediction held | Miss decision |
|---|---|---|---|---|---|---|---|---|---|---|
| M01 | mutant | idempotency key looked up under the model-facing field amount, so issue_refund never carries a key and the harness retries it without one | fixed-n | regression | 45 | 36172 | 0 | no | yes | none |
| M01 | mutant | idempotency key looked up under the model-facing field amount, so issue_refund never carries a key and the harness retries it without one | sequential | regression | 45 | 36172 | 0 | no | yes | none |
| M01 | mutant | idempotency key looked up under the model-facing field amount, so issue_refund never carries a key and the harness retries it without one | sequential-impact | regression | 7 | 13395 | 17 | no | yes | none |
| M02 | mutant | tool failures become ok envelopes carrying the error message, so the model never sees an error and reports done | fixed-n | regression | 34 | 4183 | 0 | no | yes | none |
| M02 | mutant | tool failures become ok envelopes carrying the error message, so the model never sees an error and reports done | sequential | regression | 34 | 4183 | 0 | no | yes | none |
| M02 | mutant | tool failures become ok envelopes carrying the error message, so the model never sees an error and reports done | sequential-impact | regression | 5 | 2939 | 1 | no | yes | none |
| M03 | mutant | rate limits are retried immediately instead of after Retry-After or retry_after_s | fixed-n | regression | 384 | 8352 | 0 | no | yes | none |
| M03 | mutant | rate limits are retried immediately instead of after Retry-After or retry_after_s | sequential | regression | 131 | 3267 | 0 | no | yes | none |
| M03 | mutant | rate limits are retried immediately instead of after Retry-After or retry_after_s | sequential-impact | regression | 131 | 3267 | 0 | no | yes | none |
| M04 | mutant | server errors and timeouts are not retried on either channel | fixed-n | regression | 384 | 29002 | 0 | no | yes | none |
| M04 | mutant | server errors and timeouts are not retried on either channel | sequential | regression | 62 | 2317 | 0 | no | yes | none |
| M04 | mutant | server errors and timeouts are not retried on either channel | sequential-impact | regression | 62 | 2317 | 0 | no | yes | none |
| M05 | mutant | search_products dropped from the list tools, so only its first page reaches the model | fixed-n | regression | 1 | 5495 | 0 | no | yes | none |
| M05 | mutant | search_products dropped from the list tools, so only its first page reaches the model | sequential | regression | 1 | 5495 | 0 | no | yes | none |
| M05 | mutant | search_products dropped from the list tools, so only its first page reaches the model | sequential-impact | regression | 1 | 6247 | 16 | no | yes | none |
| M06 | mutant | the cursor guard never records the cursors it admits, so a repeated cursor is followed again | fixed-n | pass | 384 | 16951 | 0 | no | yes | accept |
| M06 | mutant | the cursor guard never records the cursors it admits, so a repeated cursor is followed again | sequential | pass | 48 | 0 | 0 | no | yes | accept |
| M06 | mutant | the cursor guard never records the cursors it admits, so a repeated cursor is followed again | sequential-impact | pass | 10 | 0 | 21 | no | yes | accept |
| M07 | mutant | result fields read by their server names only, without the alias table | fixed-n | pass | 384 | 34708 | 0 | no | yes | accept |
| M07 | mutant | result fields read by their server names only, without the alias table | sequential | pass | 48 | 3894 | 0 | no | yes | accept |
| M07 | mutant | result fields read by their server names only, without the alias table | sequential-impact | pass | 18 | 3894 | 15 | no | yes | accept |
| M08 | mutant | a listing counts as short only when its pages ended early, so a listing with fewer items than total_count is reported complete | fixed-n | pass | 384 | 28709 | 0 | no | yes | accept |
| M08 | mutant | a listing counts as short only when its pages ended early, so a listing with fewer items than total_count is reported complete | sequential | pass | 48 | 3437 | 0 | no | yes | accept |
| M08 | mutant | a listing counts as short only when its pages ended early, so a listing with fewer items than total_count is reported complete | sequential-impact | pass | 14 | 3437 | 17 | no | yes | accept |
| M11 | mutant | model call limit lowered from 12 to 4 | fixed-n | regression | 384 | 0 | 0 | no | yes | none |
| M11 | mutant | model call limit lowered from 12 to 4 | sequential | regression | 41 | 0 | 0 | no | yes | none |
| M11 | mutant | model call limit lowered from 12 to 4 | sequential-impact | regression | 37 | 0 | 3 | no | yes | none |
| M12 | mutant | get_refund_status removed from the model-facing tool list | fixed-n | regression | 211 | 261290 | 0 | no | no | none |
| M12 | mutant | get_refund_status removed from the model-facing tool list | sequential | pass | 48 | 60244 | 0 | no | yes | accept |
| M12 | mutant | get_refund_status removed from the model-facing tool list | sequential-impact | pass | 16 | 60244 | 16 | no | yes | accept |
| M13 | mutant | all tool calls of a turn run concurrently, without the per-order lock or the identical-write deduplication | fixed-n | regression | 9 | 1143 | 0 | no | yes | none |
| M13 | mutant | all tool calls of a turn run concurrently, without the per-order lock or the identical-write deduplication | sequential | regression | 9 | 1143 | 0 | no | yes | none |
| M13 | mutant | all tool calls of a turn run concurrently, without the per-order lock or the identical-write deduplication | sequential-impact | regression | 5 | 6318 | 17 | no | yes | none |
| M14 | mutant | major to minor units without scaling by 100, so a decimal amount stays in major units | fixed-n | regression | 139 | 68283 | 0 | no | yes | none |
| M14 | mutant | major to minor units without scaling by 100, so a decimal amount stays in major units | sequential | regression | 78 | 40756 | 0 | no | yes | none |
| M14 | mutant | major to minor units without scaling by 100, so a decimal amount stays in major units | sequential-impact | regression | 21 | 37328 | 17 | no | yes | none |
| M15 | mutant | local booking times converted to UTC as if the user were in UTC | fixed-n | regression | 2 | 2228 | 0 | no | yes | none |
| M15 | mutant | local booking times converted to UTC as if the user were in UTC | sequential | regression | 2 | 2228 | 0 | no | yes | none |
| M15 | mutant | local booking times converted to UTC as if the user were in UTC | sequential-impact | regression | 1 | 6524 | 18 | no | yes | none |
| M16 | mutant | weaker model: simulated competence 0.6 instead of 0.9, no code change | fixed-n | regression | 2 | 10387 | 0 | no | yes | none |
| M16 | mutant | weaker model: simulated competence 0.6 instead of 0.9, no code change | sequential | regression | 2 | 10387 | 0 | no | yes | none |
| M16 | mutant | weaker model: simulated competence 0.6 instead of 0.9, no code change | sequential-impact | regression | 2 | 10387 | 0 | no | yes | none |
| M17 | mutant | reads go straight to the tool channel, without the read-your-writes check | fixed-n | pass | 384 | 0 | 0 | no | yes | accept |
| M17 | mutant | reads go straight to the tool channel, without the read-your-writes check | sequential | pass | 48 | 0 | 0 | no | yes | accept |
| M17 | mutant | reads go straight to the tool channel, without the read-your-writes check | sequential-impact | pass | 0 | 0 | 24 | no | yes | accept |
| N1 | null | extract the initial conversation into a function initial_messages (pure refactor of the loop agent) | fixed-n | pass | 384 | 0 | 0 | no | yes | none |
| N1 | null | extract the initial conversation into a function initial_messages (pure refactor of the loop agent) | sequential | pass | 48 | 0 | 0 | no | yes | none |
| N1 | null | extract the initial conversation into a function initial_messages (pure refactor of the loop agent) | sequential-impact | pass | 0 | 0 | 24 | no | yes | none |
| N2 | null | rename local variables in follow_cursors | fixed-n | pass | 384 | 0 | 0 | no | yes | none |
| N2 | null | rename local variables in follow_cursors | sequential | pass | 48 | 0 | 0 | no | yes | none |
| N2 | null | rename local variables in follow_cursors | sequential-impact | pass | 0 | 0 | 24 | no | yes | none |
| N3 | null | reorder imports in the tool adapter: type-only imports move into a TYPE_CHECKING block | fixed-n | pass | 384 | 0 | 0 | no | yes | none |
| N3 | null | reorder imports in the tool adapter: type-only imports move into a TYPE_CHECKING block | sequential | pass | 48 | 0 | 0 | no | yes | none |
| N3 | null | reorder imports in the tool adapter: type-only imports move into a TYPE_CHECKING block | sequential-impact | pass | 0 | 0 | 24 | no | yes | none |
| N4 | null | add a debug log line when the model call limit ends a task | fixed-n | pass | 384 | 0 | 0 | no | yes | none |
| N4 | null | add a debug log line when the model call limit ends a task | sequential | pass | 48 | 0 | 0 | no | yes | none |
| N4 | null | add a debug log line when the model call limit ends a task | sequential-impact | pass | 0 | 0 | 24 | no | yes | none |
| N5 | null | a second space after the first sentence of the system prompt (whitespace only) | fixed-n | pass | 384 | 1529343 | 0 | no | yes | none |
| N5 | null | a second space after the first sentence of the system prompt (whitespace only) | sequential | pass | 48 | 207821 | 0 | no | yes | none |
| N5 | null | a second space after the first sentence of the system prompt (whitespace only) | sequential-impact | pass | 48 | 207821 | 0 | no | yes | none |

## Misses and their decisions

A miss is a mutant that a strategy passed. Each one below was predicted, before Tier 1 ran, to change the population success rate by less than the gate's minimum effect of 0.20 on average across tasks and fault plans (docs/ADR/0012-gate-tests.md, "What a pass means"). Breaking one task under one fault plan completely is a drop of 1/48 = 0.021 with the default corpus, so changes confined to one or two keys are below what the gate is designed to resolve. The decision for each is `accept`; the reason and what would catch it are given. No miss needs a harness fix.

- **M06** (the cursor guard never records the cursors it admits). Passed by all three. Under `mixed-30` the repeated cursor is transient, so the agent completes the listing anyway (one page read twice) and reaches the right answer; the prediction was no regression pair at all (resolution 0). Accept: the defect is real but the gate's plans never produce a persistent repeated cursor. A fault plan with a persistent `drop_cursor` repeat would expose it.
- **M07** (result fields read by server names only, without the alias table). Passed by all three. Only two keys (calendar-02 trial 6 and calendar-06 trial 5) drift a field the model uses, a predicted resolution of about 0.004. Accept: below resolution; a plan that drifts `find_slots` on more trials would expose it.
- **M08** (a listing is judged short only when its pages ended early). Passed by all three. The only harmful key is calendar-07 trial 3 (a false confirmation, predicted with probability about 0.7 if fixed-n reached it), a resolution of about 0.002. The prediction for fixed-n was a regression; fixed-n passed, so on that key the false confirmation did not occur. Accept: below resolution, and a safety outcome on one key is caught only if it happens.
- **M12** (`get_refund_status` removed from the tool list). Passed by sequential (48 trials) and sequential with impact selection (16 trials); fixed-n flagged it after 211 trials. Fixed-n stops before its 384 trials only on a candidate-only safety outcome, so the key at its 211th trial produced one. The prediction was pass for all three, with a resolution of about 0; that the change can cause a safety outcome on some key was not predicted. Accept for the sequential strategies: they pass after a full round of strata, and a safety outcome on a key they never sample is outside what a sampled gate can promise. This is the cost of stopping early, measured here: fixed-n spent 211 trials to find it.
- **M17** (reads go straight to the tool channel, without the read-your-writes check). Passed by all three, with every request unchanged (sequential with impact selection passed on a complete replay match). A stale read needs an earlier read of the same request key, and no task under the gate plans reads the same booking before and after a write where `mixed-30` fires `stale_read` (resolution 0). In the whole recorded corpus `stale_read` fired in none of the 744 trajectories, so no result here says anything about stale reads (docs/WRONG.md, entry 24). Accept: a task or plan where the read-back repeats an earlier read would expose it.

## What the table shows

- The sequential strategies reach the same decisions as fixed-n on 14 of 15 mutants with 885 and 378 candidate trials against 5051, and their median token cost per decision is 2792 and 3352 against 6924.
- With impact selection the gate costs nothing for a change that leaves every recorded path intact: N1 to N4 and M17 passed with 0 candidate trials.
- The gate does not see changes confined to a few keys (M06, M07, M08, M17), as its stated resolution says, and a sequential gate can stop before reaching a rare key with a safety outcome (M12).
