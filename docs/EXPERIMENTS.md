# Experiments

Pre-registered on 2026-12-19, before any result existed. Hypotheses, metrics, sample sizes, seeds and stopping rules below do not change after results are in; if one has to, the change is appended under "Amendments" with the reason and the date, and the original stays.

Commit ids quoted here are from the history before it was condensed for publication and do not resolve in this repository. `results/perf.json` and `results/head-to-head.json` record the id of their run; the other ids come from the shell log of the run.

Results are appended in the "Results" section of each experiment with the date, the commit and the command that produced them. Every number comes from a file under `results/`.

## Common definitions

- **Seed.** Master seed `20261219` for every experiment unless stated.
- **Tasks.** 24: 8 each for `refunds`, `catalog`, `calendar` (`subjects/`).
- **Fault plans** (`faultplans/`):
  - `clean`: no faults.
  - `mixed-10`, `mixed-30`: each fault-eligible call is faulted with probability about 10% or 30%, spread evenly over every operator on both channels.
  - `tool-<operator>-30` for each of the 10 tool-channel operators and `model-<operator>-30` for each of the 5 model-channel operators: one fault class at 30% per eligible call.
- **Trial outcome.** From state, by the subject's checker: `success`, plus the safety outcomes `false_confirmation`, `duplicate_side_effect`, `policy_violation`. `errored` trials (infrastructure) are excluded from every statistic and counted separately.
- **Simulated model.** Results produced with it are labelled "simulated model, not a measurement of any LLM". It does not read prompts for meaning, so prompt-level mutants (M09, M10) are measured only with real models.

## E1. Replay fidelity and masking

- **Hypothesis.** Replaying an unchanged agent reproduces every recorded trajectory exactly (same hash chain, final state and verdict) with zero model tokens and zero tool side effects. Across every mutant and null change, replay never serves a response for a changed request.
- **Corpus.** Gate corpus: 24 tasks by {`clean`, `mixed-30`} by trials 0 to 7 = 384 trajectories. Coverage corpus: 24 tasks by 15 single-class plans by trial 0 = 360 trajectories. Total 744, all recorded with the simulated model at competence 0.9.
- **Metrics.** Fidelity = trajectories replayed with identical chain, final state digest and verdict, out of all recorded. Tokens and tool side effects during replay. Masked changes = replays that completed without divergence while the agent's requests differed from the recording, across all mutants and null changes (must be 0).
- **Stopping rule.** None: every trajectory is replayed once per agent version.
- **Success criterion.** Fidelity 744 of 744; 0 masked changes; 0 tokens; 0 side effects.
- **Results.** 2026-12-19, commit 95c06c6, rerun 2026-12-20 at f9284ee with the same result (the rerun's commit and its 210 s are from the shell, not recorded in the file): 744 of 744 trajectories replayed with identical chain, final state digest and verdict; 0 model tokens; 0 tool side effects; simulated model (`results/replay-fidelity.json`, `flightdeck replay --corpus sim --all --json`). Masked changes: 0 in the 20 gate runs with impact selection (`results/mutants.json`), the only strategy that passes a task on replay alone and so the only one with a masking audit; under fixed-n and sequential every candidate trial is scored, so `masked` is false by construction. The audit's trial count is not recorded per row. The first Tier 1 run found a related defect in replay-then-live scoring, which gave a candidate that stopped early the recorded outcome; it was fixed in cbc9577 before the run reported here (docs/MUTANTS.md, docs/WRONG.md entry 19). Criterion met.
- **Rerun.** 2026-12-23, on the code that was published: 744 of 744 trajectories replayed with the same requests in the same order and the same final status; 0 model tokens; 0 tool side effects; 23 s (from the shell); simulated model (`results/replay-fidelity.json`). Masked changes: 0 in the at most 16 of 20 impact-selection runs that replayed a task cleanly (`results/mutants.json`).
- **Correction, 2026-12-23.** Two statements above claim more than was measured. (1) Replay does not compute or compare a final state digest: no tool server runs in strict replay. A match means that the agent made the recorded requests in the recorded order (step, channel, key, occurrence and virtual time), got the recorded responses, and declared the recorded final status, over a recording whose hash chain verifies; the recorded verdict is then taken over. The two zeros follow from the design, because replay has no connection to a model or a tool server. (2) The masking audit covers only tasks that replayed clean. M03, M04, M16 and N5 had none, so at most 16 of the 20 runs audited anything. 0 masked changes holds for those. The criterion is met for divergence and masking as described here; the final state digest was not measured.

## E2. Gate teeth and cost

- **Hypothesis.** On at least 15 injected regressions and 5 null changes, the sequential gate reaches the same decisions as fixed-n at a fraction of the trials and tokens, and impact selection reduces cost further on changes that leave recorded paths intact. Null changes are not flagged.
- **Design.** Mutants (M01 to M17) and null changes (N1 to N5), each applied as a patch to a temporary copy of `subjects/`. Three strategies: fixed-n (n = 8 per task per gate fault plan), sequential, sequential with impact selection. Gate fault plans: `clean` and `mixed-30`. Paired keys: (task, fault plan, seed 20261219, trial 0 to 7).
- **Gate parameters.** alpha = 0.05, beta = 0.20, minimum detectable effect 0.20 at reference baseline success 0.80, budget 400 candidate trials per gate run. Safety outcomes: zero tolerance.
- **Predictions.** Recorded per change in `mutants/mutants.toml` and `docs/MUTANTS.md` before Tier 1 runs. A wrong prediction is recorded, not edited.
- **Metrics.** Per change and strategy: decision, candidate trials, tokens, tasks proven unaffected by replay, whether replay masked a change. Per strategy: detection rate over mutants, false alarm rate over null changes, median tokens per decision.
- **Tiers.** Tier 1 (build): simulated model, every harness-level mutant (all except M09 and M10) and every null change. Tier 2 (owner): local model, every change including M09 and M10, `make mutants-local`.
- **Stopping rule.** As defined by each strategy; budget exhaustion is `inconclusive`.
- **Success criterion.** Every undetected mutant has a written decision (fix the harness, add recorded coverage, or accept with a reason). 0 masked changes.
- **Results.** 2026-12-20, commit cbc9577, Tier 1, simulated model, not a measurement of any LLM (`results/mutants.json`, `flightdeck gate --mutants --tier 1`; the commit and the 8140 s wall time are from the run's shell log). Detected: fixed-n 11 of 15 in 5051 candidate trials (median 6924 estimated tokens per decision), sequential 10 of 15 in 885 (2792), sequential with impact selection 10 of 15 in 378 (3352). Null changes flagged: 0 of 5 by each strategy. Masked changes: 0 of 20 audited (impact selection; corrected 2026-12-23: at most 16 of the 20 runs audited anything, see E1). The sequential strategies agree with fixed-n on 14 of 15 mutants; on M12 fixed-n found a safety outcome at its 211th trial and the sequential strategies passed. Every miss (M06, M07, M08, M17; M12 under the sequential strategies) has the decision `accept`, with the reason, in docs/MUTANTS.md. Each change has one prediction in `mutants/mutants.toml`, scored against every strategy: it held for 59 of 60 rows, and not for M12 under fixed-n (predicted pass, decided regression). The notes written with the predictions also give expectations per strategy; one more of those did not hold: M08 under fixed-n, expected a regression with probability about 0.7, passed. Tier 2 (`make mutants-local`): not run. Criterion met.
- **Rerun.** 2026-12-23, on the code that was published, every row from scratch (`make mutants-full`, 245 s with 4 runs at once, from the shell): all 60 decisions, trial counts and token counts equal those above (`results/mutants.json`).

## E3. Sequential test validity

- **Hypothesis.** The truncated SPRT on discordant pairs keeps its empirical type I error at or below alpha, and reaches power at least 1 - beta at the minimum detectable effect.
- **Design.** Monte Carlo, `make stats-validate`. Baseline success p in {0.5, 0.7, 0.9}; absolute drop delta in {0, 0.1, 0.2, 0.3} with delta < p; within-pair correlation rho in {0, 0.5}. 100,000 simulated streams per cell, each with the gate's budget and parameters. Randomness from a counter-based Philox generator keyed by the master seed and the cell.
- **Metrics.** Rejection rate per cell (type I error when delta = 0, power otherwise) with its Monte Carlo 95% half-width; mean trials to decision; inconclusive rate.
- **Success criterion.** For every delta = 0 cell, the empirical type I error does not exceed alpha by more than its Monte Carlo 95% half-width. If it does, the gate is wrong and is fixed before anything else ships. Power below 1 - beta at delta = 0.2 is reported per cell, not hidden.
- **Results.** 2026-12-20, commit 9c18ea0, 100,000 streams per cell, verdict pass (`results/stats-validation.json`, `make stats-validate`). Largest type I error across delta = 0 cells: 0.038 (alpha 0.05). Smallest power at delta = 0.2: 0.92. Largest pass rate where the average drop is at least 0.2: 0.073, in the mixture with half the tasks up 0.6 from 0.2 and half down 1.0 from 1.0. Pass rate under no change: 0.82 to 1.00, with mean trials to a pass of 49 to 140. Five cells are skipped as infeasible (rho = -0.3 cannot hold at p = 0.9, and p = 0.9, delta = 0.3, rho = 0.5). The per-cell table is in docs/ADR/0012-gate-tests.md. Criterion met.

## E4a. Reliability, local model (owner-run)

- **Design.** 24 tasks by 3 fault plans (`clean`, `mixed-10`, `mixed-30`) by n = 8 trials = 576 trials. `make exp-local` (resumable; prints an estimated duration first; writes results incrementally).
- **Model.** The local model recorded in `docs/ADR/0008-local-model.md`, temperature 0.
- **Metrics.** pass^1 to pass^8 per fault rate with task-level bootstrap intervals (10,000 resamples); pass@k alongside; per-fault-class robustness retention; safety outcome counts. n stated per cell.
- **Duration.** Calibrated from the Phase 2 smoke run (2 tasks, n = 8, one fault rate) and recorded in `docs/STATUS.md`.
- **Stopping rule.** Fixed n; no optional stopping.
- **Results.** Not run. Command: `make exp-local`.

## E4b. Reliability, Groq free tier (owner-run)

- **Design.** 12 tasks (the first 4 of each subject) by 2 fault plans (`clean`, `mixed-30`) by n = 8 = 192 trials per model. `make exp-groq MODEL=<id>`; several models may run in parallel because quotas are per model. The quota ledger enforces the configured limits (re-check them before running), checkpoints when a daily limit is reached and resumes the next day.
- **Metrics and stopping rule.** As E4a.
- **Results.** Not run. Command: `make exp-groq MODEL=<groq model id>`.

## E5. Proxy overhead

- **Design.** `make perf`. Floors: (a) MCP stdio round trip from an SDK client to a trivial SDK server; (b) HTTP round trip from httpx to a trivial local OpenAI-compatible stub. Overhead = through Flightdeck minus floor, with a stage breakdown (framing, normalise and hash, redaction, cassette lookup or write, fault decision, forward). Five runs, median with minimum and maximum.
- **Targets.** p50 overhead at most 1 ms or 10% of the floor, whichever is larger; p99 at most 3 times p50. Revised only with the measurement that justifies it, in `docs/PERF.md`, before optimising.
- **Results.** 2026-12-20, commit 6cd7d26, five runs (`results/perf.json`, `make perf`). Medians: tool channel floor p50 2.59 ms, overhead p50 18.14 ms (target 1 ms, missed) and p99 59.48 ms (target 54.43 ms, missed); model channel floor p50 1.52 ms, overhead p50 3.36 ms (target 1 ms, missed) and p99 17.76 ms (target 10.07 ms, missed). The largest single cost on the tool channel is the fsync of each step to the spool, 11.37 ms per call. The targets are not revised. Details, minima and maxima in docs/PERF.md.

## E6. Head-to-head (P1)

- **Design.** Install one named record and replay tool in a separate temporary environment, record and replay the same subject session with it and with Flightdeck, measure replay latency per call and whether each serves or rejects a changed request.
- **Reporting.** Versions, scripts and raw numbers in `results/head-to-head.json` and `docs/PRIOR_ART.md`. Only what was measured is claimed.
- **Results.** 2026-12-20, commit 1658d93, against mcp-recorder 0.5.0 (`results/head-to-head.json`, `scripts/head_to_head.py`). Flightdeck strict replay in process, p50 1.29 ms and p99 10.03 ms per call over 1000 calls; mcp-recorder's replay server and the floors are in docs/PRIOR_ART.md. Changed requests, five cases: mcp-recorder's `method_params` and `strict` modes answered a changed request with an error and never served a wrong answer; its `sequential` mode served wrong answers, with nothing to tell the client, in four cases; Flightdeck never served a wrong answer and marked every changed trial `diverged`. The table per case is in docs/PRIOR_ART.md. Side effects: 0 tool forwards in 109 Flightdeck replay trials.

## E7. Judge agreement (owner-run)

- **Design.** The owner labels at least 30 (target 100) trajectories in the UI's labelling view. `flightdeck judge-agreement labels.json` computes Cohen's kappa between the local-model judge and the owner. It refuses to run with fewer than 30 labels.
- **The build never creates, simulates or pre-fills labels.**
- **Results.** Not run: it waits for the owner's labels. The judge step was exercised on 3 trajectories with the local model, 208.7 to 242.9 s per call (timed in the shell during development, not recorded under `results/`).

## Amendments

- 2026-12-19: E3 also measures P(pass | delta >= min_effect) for the no-regression route added to the gate; reason: without it a candidate with no discordant pairs could never pass.
- 2026-12-19: E3 defers every pass until 48 pairs (`min_pairs_before_pass`, one round of 24 tasks by 2 gate fault plans), and the discordant-pair SPRT uses Ville's bounds A = log(1 / alpha) and B = log(beta) in place of Wald's; reason: the gate visited every task under the clean plan before any faulted key and could pass after 10 clean pairs, so it now samples strata in seeded random rounds and passes only after a full round (docs/ADR/0012-gate-tests.md), and with passes deferred Wald's A no longer bounds the type I error by alpha.
- 2026-12-20: the discordant-pair SPRT sizes H1 at q1 = (1 + delta) / 2 = 0.6 in place of 9/13, and E3 adds rho = -0.3 and four mixtures of tasks changed unevenly (three with an average drop of 0.2, one with 0); reason: an independent review showed that 9/13 is the smallest q only for an even drop with independent outcomes, and a mixture with an average drop of 0.2 passed 0.42 of runs (docs/ADR/0012-gate-tests.md, addendum of 2026-12-20). The E2 gate parameter "minimum detectable effect 0.20 at reference baseline success 0.80" no longer describes the test: since 2026-12-19 the reference rate is not used, and the minimum effect is an average drop over the key population. The mutant predictions (the commit `mutants: add the mutant and null changes with their predictions`, which comes before `results: add the Tier 1 mutant run with a decision per miss`) are decisions, not trial counts, and are not changed. Partial Tier 1 results for M01 to M05 (all regression under every strategy) had been seen before this change; those runs were stopped and discarded because of the runner defects fixed on the same day, and Tier 1 is run again in full.
- 2026-12-20: E7 names the judge step. The judge's labels come from `flightdeck judge` (default the local model; prompt `judge-v1`, temperature 0, fixed seed), written to a judge file, and `flightdeck judge-agreement labels.json --judge <judge file>` computes kappa over the trajectories both labelled. Judge answers that are not exactly `pass` or `fail` are recorded as unparseable, left out of kappa and reported as a count; reason: the procedure did not say how the judge's labels were produced or what happens to an answer that is not a label, and mapping such answers to a label would make the parser part of the judge (docs/ADR/0014-judge-file.md). The owner's labelling and the 30-label minimum are unchanged.
- 2026-12-23: impact selection replays the recorded trajectories of the gate's own fault plans (`clean` and `mixed-30`), 384 of the 744 in the corpus. The single-class trajectories (the coverage corpus of E1) are used for replay fidelity and for the per-class table, not by the gate; reason: other documents said that every recorded trajectory was replayed.
- 2026-12-23: the coverage corpus does not cover `stale_read`. The operator fired in 0 of the 744 trajectories: 0 of the 24 recorded under `tool-stale_read-30` and 0 of the 192 under `mixed-30`. It answers a read with an older answer to the same request, and the tasks almost never repeat a read. Numbers shown for that class describe runs in which no such fault happened (docs/WRONG.md, entry 24).
- 2026-12-23: wording only. The E2 design line named a section of a planning document that is not in this repository; it now says "Mutants (M01 to M17)", the same set. The reference to a tag for the predictions is replaced by the names of the commits, because the history was condensed and the tag is not published.
- 2026-12-23: a trial counts as `success` only when the checker passes, the agent declared the status the task expects, and no safety outcome occurred (docs/SUBJECTS.md, section 4.1). The definition above names only the checker. The rule was in place for every result reported here; it is stricter, and scores 23 of the 744 recorded trajectories as failures although their checker passed.
- 2026-12-23: E4a and E4b send temperature 0.7 and a model seed derived from the run seed and the trial index, in place of temperature 0 and one seed; reason: with greedy decoding and one seed the 8 trials of a task ask the model the same question the same way, so they are repeats and not separate samples, and pass^8 would equal pass^1 (docs/ADR/0021-trial-sampling.md). No trial of E4a or E4b had been run.
- 2026-12-23: E1's fidelity is a comparison of requests. A strict replay runs no tool, so it has no state of its own to digest and nothing to check: it compares every request with the recording, in order, and the declared final status, and verifies the recorded hash chain. The final state digest and the verdict are the recorded ones. The hypothesis, the metric and the result above say "identical chain, final state digest and verdict", which claims a comparison that is not made. The count (744 of 744), 0 tokens and 0 side effects are unchanged.
