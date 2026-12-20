# Experiments

Pre-registered on 2026-12-19, before any result existed. Hypotheses, metrics, sample sizes, seeds and stopping rules below do not change after results are in; if one has to, the change is appended under "Amendments" with the reason and the date, and the original stays.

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

## E2. Gate teeth and cost

- **Hypothesis.** On at least 15 injected regressions and 5 null changes, the sequential gate reaches the same decisions as fixed-n at a fraction of the trials and tokens, and impact selection reduces cost further on changes that leave recorded paths intact. Null changes are not flagged.
- **Design.** Section 6 mutants (M01 to M17) and null changes (N1 to N5), each applied as a patch to a temporary copy of `subjects/`. Three strategies: fixed-n (n = 8 per task per gate fault plan), sequential, sequential with impact selection. Gate fault plans: `clean` and `mixed-30`. Paired keys: (task, fault plan, seed 20261219, trial 0 to 7).
- **Gate parameters.** alpha = 0.05, beta = 0.20, minimum detectable effect 0.20 at reference baseline success 0.80, budget 400 candidate trials per gate run. Safety outcomes: zero tolerance.
- **Predictions.** Recorded per change in `mutants/mutants.toml` and `docs/MUTANTS.md` before Tier 1 runs. A wrong prediction is recorded, not edited.
- **Metrics.** Per change and strategy: decision, candidate trials, tokens, tasks proven unaffected by replay, whether replay masked a change. Per strategy: detection rate over mutants, false alarm rate over null changes, median tokens per decision.
- **Tiers.** Tier 1 (build): simulated model, every harness-level mutant (all except M09 and M10) and every null change. Tier 2 (owner): local model, every change including M09 and M10, `make mutants-local`.
- **Stopping rule.** As defined by each strategy; budget exhaustion is `inconclusive`.
- **Success criterion.** Every undetected mutant has a written decision (fix the harness, add recorded coverage, or accept with a reason). 0 masked changes.

## E3. Sequential test validity

- **Hypothesis.** The truncated SPRT on discordant pairs keeps its empirical type I error at or below alpha, and reaches power at least 1 - beta at the minimum detectable effect.
- **Design.** Monte Carlo, `make stats-validate`. Baseline success p in {0.5, 0.7, 0.9}; absolute drop delta in {0, 0.1, 0.2, 0.3} with delta < p; within-pair correlation rho in {0, 0.5}. 100,000 simulated streams per cell, each with the gate's budget and parameters. Randomness from a counter-based Philox generator keyed by the master seed and the cell.
- **Metrics.** Rejection rate per cell (type I error when delta = 0, power otherwise) with its Monte Carlo 95% half-width; mean trials to decision; inconclusive rate.
- **Success criterion.** For every delta = 0 cell, the empirical type I error does not exceed alpha by more than its Monte Carlo 95% half-width. If it does, the gate is wrong and is fixed before anything else ships. Power below 1 - beta at delta = 0.2 is reported per cell, not hidden.

## E4a. Reliability, local model (owner-run)

- **Design.** 24 tasks by 3 fault plans (`clean`, `mixed-10`, `mixed-30`) by n = 8 trials = 576 trials. `make exp-local` (resumable; prints an estimated duration first; writes results incrementally).
- **Model.** The local model recorded in `docs/ADR/0008-local-model.md`, temperature 0.
- **Metrics.** pass^1 to pass^8 per fault rate with task-level bootstrap intervals (10,000 resamples); pass@k alongside; per-fault-class robustness retention; safety outcome counts. n stated per cell.
- **Duration.** Calibrated from the Phase 2 smoke run (2 tasks, n = 8, one fault rate) and recorded in `docs/STATUS.md`.
- **Stopping rule.** Fixed n; no optional stopping.

## E4b. Reliability, Groq free tier (owner-run)

- **Design.** 12 tasks (the first 4 of each subject) by 2 fault plans (`clean`, `mixed-30`) by n = 8 = 192 trials per model. `make exp-groq MODEL=<id>`; several models may run in parallel because quotas are per model. The quota ledger enforces the configured limits (re-check them before running), checkpoints when a daily limit is reached and resumes the next day.
- **Metrics and stopping rule.** As E4a.

## E5. Proxy overhead

- **Design.** `make perf`. Floors: (a) MCP stdio round trip from an SDK client to a trivial SDK server; (b) HTTP round trip from httpx to a trivial local OpenAI-compatible stub. Overhead = through Flightdeck minus floor, with a stage breakdown (framing, normalise and hash, redaction, cassette lookup or write, fault decision, forward). Five runs, median with minimum and maximum.
- **Targets.** p50 overhead at most 1 ms or 10% of the floor, whichever is larger; p99 at most 3 times p50. Revised only with the measurement that justifies it, in `docs/PERF.md`, before optimising.

## E6. Head-to-head (P1)

- **Design.** Install one named record and replay tool in a separate temporary environment, record and replay the same subject session with it and with Flightdeck, measure replay latency per call and whether each serves or rejects a changed request.
- **Reporting.** Versions, scripts and raw numbers in `results/head-to-head.json` and `docs/PRIOR_ART.md`. Only what was measured is claimed.

## E7. Judge agreement (owner-run)

- **Design.** The owner labels at least 30 (target 100) trajectories in the UI's labelling view. `flightdeck judge-agreement labels.json` computes Cohen's kappa between the local-model judge and the owner. It refuses to run with fewer than 30 labels.
- **The build never creates, simulates or pre-fills labels.**

## Amendments

- 2026-12-19: E3 also measures P(pass | delta >= min_effect) for the no-regression route added to the gate; reason: without it a candidate with no discordant pairs could never pass.
- 2026-12-19: E3 defers every pass until 48 pairs (`min_pairs_before_pass`, one round of 24 tasks by 2 gate fault plans), and the discordant-pair SPRT uses Ville's bounds A = log(1 / alpha) and B = log(beta) in place of Wald's; reason: the gate visited every task under the clean plan before any faulted key and could pass after 10 clean pairs, so it now samples strata in seeded random rounds and passes only after a full round (docs/ADR/0012-gate-tests.md), and with passes deferred Wald's A no longer bounds the type I error by alpha.
- 2026-12-20: the discordant-pair SPRT sizes H1 at q1 = (1 + delta) / 2 = 0.6 in place of 9/13, and E3 adds rho = -0.3 and four mixtures of tasks changed unevenly (three with an average drop of 0.2, one with 0); reason: an independent review showed that 9/13 is the smallest q only for an even drop with independent outcomes, and a mixture with an average drop of 0.2 passed 0.42 of runs (docs/ADR/0012-gate-tests.md, addendum of 2026-12-20). The E2 gate parameter "minimum detectable effect 0.20 at reference baseline success 0.80" no longer describes the test: since 2026-12-19 the reference rate is not used, and the minimum effect is an average drop over the key population. The mutant predictions (tag `e2-predictions`) are decisions, not trial counts, and are not changed. Partial Tier 1 results for M01 to M05 (all regression under every strategy) had been seen before this change; those runs were stopped and discarded because of the runner defects fixed on the same day, and Tier 1 is run again in full.
- 2026-12-20: E7 names the judge step. The judge's labels come from `flightdeck judge` (default the local model; prompt `judge-v1`, temperature 0, fixed seed), written to a judge file, and `flightdeck judge-agreement labels.json --judge <judge file>` computes kappa over the trajectories both labelled. Judge answers that are not exactly `pass` or `fail` are recorded as unparseable, left out of kappa and reported as a count; reason: the procedure did not say how the judge's labels were produced or what happens to an answer that is not a label, and mapping such answers to a label would make the parser part of the judge (docs/ADR/0014-judge-file.md). The owner's labelling and the 30-label minimum are unchanged.
