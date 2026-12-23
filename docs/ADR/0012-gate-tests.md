# ADR 0012: Statistical tests of the gate

Status: accepted, 2026-12-19. Amended 2026-12-19: second test (no regression), q1 sized at the worst-case baseline rate, Clopper-Pearson rule for fixed-n. Amended again 2026-12-19: seeded sampling order, one full round of strata before a pass, and Ville bounds A = log(1 / alpha) and B = log(beta) for the discordant-pair test. Amended 2026-12-20: errored trials and an exclusion bound; q1 = (1 + delta) / 2 for any mix of task-level changes (addenda below).

## Context

The gate decides whether a candidate agent regressed against a baseline. Trial outcomes are binary and noisy, tasks differ widely in difficulty, fault plans change success rates, and every candidate trial costs tokens. The gate must keep its false alarm rate at alpha, pass a regression of the minimum effect with probability at most beta, spend as few trials as it can, and never report `pass` without evidence (I6).

## Decision

### Pairing and the SPRT on discordant pairs

A candidate trial is paired with the baseline trial that has the same task, fault plan, seed and trial index, so both face the same fault schedule. Pairs where both pass or both fail say nothing about which agent is better. Conditional on a pair being discordant, let q be the probability that it is a regression (baseline passed, candidate failed). With no regression q = 0.5, whatever the task's success rate, the fault plan or the within-pair correlation: correlation moves the same mass out of both discordant cells (`flightdeck/stats/correlated.py`). So H0 q = 0.5 has a single null distribution across tasks and plans, which lets one pair of bounds serve the whole gate. This is the sequential form of McNemar's test.

A sequential probability ratio test tests H0 q = 0.5 against H1 q = q1. After r regressions and i improvements the log likelihood ratio is r log(2 q1) + i log(2 (1 - q1)). Regression is decided when the LLR reaches A = log(1 / alpha); the no-regression bound is B = log(beta).

These are Ville's thresholds, not Wald's A = log((1 - beta) / alpha) and B = log(beta / (1 - alpha)). Wald's bounds assume the run stops at the first crossing of either bound. The gate does not: a crossing of B before coverage is complete (below) is recorded and the run continues, so the LLR may later reach A. The bound used is Ville's inequality. Under H0 the likelihood ratio of the discordant pairs is a nonnegative martingale with mean 1, so P(the LLR ever reaches log(1 / alpha)) <= alpha, over any number of pairs and whatever the stopping rule. For q >= q1 the inverse ratio is a nonnegative supermartingale, so P(the LLR ever reaches log(beta)) <= beta. With Wald's A = log 16, Ville gives only 1/16 = 0.0625, and an E3 run with Wald's bounds measured 0.0504 at p = 0.5 with deferred passes (that run's output was not committed; the figure is from the run at the time, superseded by the committed results). `packages/flightdeck/tests/stats/test_sprt.py` checks both bounds by exact enumeration over 150 pairs with no stop at the other boundary. Each step is a fixed jump, so the LLR overshoots the bound and the realised rates are lower.

### q1 from the minimum detectable effect

With baseline success p, candidate success p - delta and independent trials:

- P(regression pair) = p (1 - p + delta)
- P(improvement pair) = (1 - p) (p - delta)
- q(p) = p (1 - p + delta) / (p (1 - p + delta) + (1 - p) (p - delta))

q(p) depends on the baseline rate. The first version sized H1 at a reference rate (p = 0.8, q1 = 8/11). For a true drop of 0.2 at p = 0.5 or 0.7, q is only 0.70, below 8/11, and E3 measured that the test then accepted H0 in 24% of runs, above beta. The gate now sizes H1 at the rate where q is smallest. Setting the derivative of q(p) to zero gives p = (1 + delta) / 2, and

    q1 = (1 + delta)^2 / ((1 + delta)^2 + (1 - delta)^2)

which is 9/13 = 0.692 at delta = 0.2 (`worst_case_q1`). Every baseline rate then gives q >= q1 for a drop of delta under independence, and positive within-pair correlation raises q further (0.869 at p = 0.5 and 0.7 with rho = 0.5). With q1 = 9/13, A = log 20 and B = log 0.2: ten regressions in a row reject, and four improvements in a row reach the no-regression bound. `GateConfig.reference_success` no longer affects the test. Superseded on 2026-12-20: 9/13 holds only for an even drop with independent outcomes, and q1 is now (1 + delta) / 2 (addendum below).

### The no-regression test

The discordant-pair SPRT never moves when the candidate behaves like the baseline. An unchanged agent, or a null change, produces few or no discordant pairs and could only end inconclusive. A second test counts every pair. Let r be the probability that a pair is a regression. If the candidate's success rate is lower by delta, then

    P(C fail) = P(B fail, C fail) + P(B pass, C fail) <= P(B fail) + r,   so   r >= P(C fail) - P(B fail) = delta

whatever the baseline rate and whatever the correlation. The test is an SPRT on the indicator "this pair is a regression" with H_reg r = min_effect against H_ok r = min_effect / 4. Its LLR is log L(H_ok) / L(H_reg), with steps log(1/4) per regression pair and log(0.95 / 0.8) per other pair at min_effect = 0.2. It accepts H_ok when the LLR reaches log(1 / beta) = log 5, and it has no boundary for accepting H_reg: failing to accept only means the run continues.

The threshold is exact. For any r >= min_effect, the likelihood ratio is a nonnegative supermartingale: the expected step factor is r (r_ok / r_reg) + (1 - r) (1 - r_ok) / (1 - r_reg), which equals 1 at r = r_reg and falls as r grows. By Ville's inequality, P(the LLR ever reaches log(1 / beta)) <= beta, with any stopping rule and any truncation. Wald's two-boundary value log((1 - alpha) / beta) would only bound this by beta / (1 - alpha) = 0.21, so it is not used. The cost of the exact threshold is under one third of a clean pair. An unchanged candidate reaches it after 10 pairs: log 5 / log(0.95 / 0.8) = 9.4. `packages/flightdeck/tests/stats/test_noregression.py` checks the bound by exact enumeration at r = 0.2, 0.25 and 0.4.

The test only adds pass decisions. Stopping a run early can only remove rejections, so it cannot raise the type I error of the regression test. Like B, its threshold holds under continuation: the run may go on after it is first reached.

### The combined decision

At each paired trial, after the safety rule:

- regression if the discordant-pair SPRT reaches A;
- otherwise pass if the discordant-pair SPRT is at or below B or the no-regression test accepts H_ok at this trial, and coverage is complete;
- otherwise continue.

At the budget the result is inconclusive (I6). Regression is checked first, so a step that crosses both is never a pass. `flightdeck/stats/gatetest.py` holds this rule and `defer_pass`, which turns a pass into a continue until coverage is complete. The gate calls them once per pair, and the Monte Carlo validation calls the same `codes` method on arrays of shape (streams, trials). Both tests share one Bernoulli likelihood-ratio implementation.

A pass can come from either route, so the chance of passing a regression is bounded by the sum of the two routes' error rates, not by beta alone. E3 measures the combined rate directly and must find it at most beta.

### Sampling order

The sequential tests treat the pairs seen so far as a sample from the key population. The previous order visited trial 0 under the first fault plan (`clean`) for every task before any `mixed-30` key. The no-regression test accepts an unchanged agent after 10 pairs, so a run could pass after 10 clean pairs on the first 10 tasks, and a change that showed only under faults or on other tasks passed without being exercised.

`flightdeck/gate/keys.py` visits keys in rounds. Round t holds every (task, fault plan) stratum once, with trial index t. Within a round the order is a Fisher-Yates shuffle driven by `flightdeck.canonical.seeds.uniform(seed, "gate-order", t, i)`, where seed is the gate seed. Any prefix of a round is therefore a uniform random sample of strata without replacement, and after m complete rounds every stratum has exactly m pairs. The order depends only on the seed and the set of keys, so a run is reproducible. Fixed-n uses the same order. It runs every key, so the order only affects where a safety regression stops it.

### Coverage before a pass

Neither pass route may end the run until every stratum among the keys under test has a counted pair: for Sequential, every task under every gate fault plan; for SequentialImpact, the affected tasks under every plan. A pair excluded under I5 (errored or diverged) does not count, so a stratum that only errors blocks a pass and the run ends inconclusive. Before coverage is complete, a trial at which a pass criterion holds is recorded in the reason ("first met after N candidate trials") and the run continues. After coverage, the run passes at the first trial at which a criterion holds at that trial. A criterion that held earlier but no longer holds does not count. Regression decisions (SPRT reaching A, or a safety regression) stop the run at once, before or after coverage.

With the default corpus a pass therefore costs at least 48 candidate trials (24 tasks by 2 plans).

The error bounds survive this rule:

- False pass. A deferred pass is a pass criterion holding at some trial at or after coverage, which is a subset of a criterion holding at some trial. Its probability is at most the probability that the no-regression LLR ever reaches log(1 / beta), which is at most beta for r >= min_effect, plus the probability that the discordant-pair LLR ever reaches log(beta), which is at most beta for q >= q1 (Ville, above). Deferral can only lower the false pass rate.
- False alarm. Continuing after a recorded acceptance gives the LLR more chances to reach A. The bound in use is P(the LLR ever reaches log(1 / alpha) | H0) <= alpha, which covers an unbounded continuation and so any rule for when to stop. This is why A is log(1 / alpha) and not Wald's value.

Both statements assume the discordant pairs behave as draws from the population: exactly so under a null that holds in every stratum (then each next pair has q = 0.5 whatever stratum it comes from, and the martingale argument needs no randomisation), and approximately otherwise. Within a round the draw is without replacement. That is at least as concentrated as with replacement (Hoeffding 1963), and E3 models the pairs as exchangeable.

### What a pass means

With keys sampled this way, r is the regression-pair rate over the key population, tasks by gate fault plans by trials, and q is the regression share of its discordant pairs. A pass bounds the probability of passing a change whose average drop in success rate across that population is at least min_effect: a drop of delta on average gives r >= delta. A change confined to a small fraction of keys can have a population drop below min_effect and pass. Breaking one task under one fault plan completely is a drop of 1/48 = 0.021 across the default corpus. That is the stated resolution of the gate. The mutant table (`results/mutants.json`) shows which mutants fall under it. A finer resolution needs a smaller min_effect or per-stratum tests, at a higher trial cost.

### Truncation and the budget

The budget counts candidate trials, 400 by default. Concordant pairs spend budget without moving the discordant-pair LLR, although they do move the no-regression test. A run that ends with neither test decided is inconclusive, never pass (I6). Truncation can only turn decisions into inconclusive runs, so it cannot raise either error rate. With the default configuration there are 24 tasks, 2 gate fault plans and 8 trials, so 384 keys, fewer than the budget.

### Fixed-n

Fixed-n runs n = 8 paired trials per task and fault plan, then applies two exact tests computed with integers or log-space sums:

- Regression if the one-sided binomial sign test on discordant pairs rejects at alpha.
- Pass if the sign test does not reject and the one-sided Clopper-Pearson upper bound at level 1 - beta on the regression-pair rate is below min_effect. This is the same event as P(X <= r | n, min_effect) < beta, and that tail is what the code compares. Clopper-Pearson coverage bounds the chance of passing a drop of min_effect by beta.
- Otherwise inconclusive.

An unchanged candidate with 384 clean pairs passes. Its bound is 1 - 0.2^(1/384) = 0.0042. A candidate with as many regressions as improvements but many of each is inconclusive.

### Safety gating

A duplicate side effect or a false confirmation is never traded against success rates. Any paired trial where the candidate has one and the baseline on the same key does not is a regression at once, reported with both trajectory hashes.

### Exclusions

Errored trials are infrastructure failures and are excluded from both tests and counted in `errored_trials` (I5). A diverged outcome in a live gate run is also an infrastructure problem: it is excluded and counted in `diverged_trials`. Excluded trials still spend budget, because they cost tokens. A pass with more than 10% of the drawn trials excluded is refused (addendum 2026-12-20).

### Impact selection and the masking audit

Sequential with impact selection first replays every recorded baseline key against the candidate. A task whose keys all have a recording and all replay without divergence costs no trials. If every task replays clean, the decision is pass with reason "complete replay match". Otherwise the combined test runs over the affected tasks only. The proof covers recorded paths only. The optional masking audit runs the skipped tasks live and compares trajectory hashes. A difference marks the result `masked` and sends that task to the tests. Audit trials are reported in `audit_trials` and are not part of the decision's cost.

### Addendum, 2026-12-20: what counts as errored, and a bound on exclusions

Two defects let a candidate that crashes pass.

- The trial supervisor turned every exception the agent raised, and the trial timeout, into `errored`. Those are the agent's failures. Now only failures of Flightdeck or of a dependency it did not inject are `errored`: an `InfrastructureError` noted inside a pipeline (provider down, tool server crash), any other `FlightdeckError`, and an exception that is not a `FlightdeckError` raised inside Flightdeck's side of an exchange (a stage, an adapter or the simulated model: a bug), which the observed exchanger notes before the agent sees it. Any other exception from the agent's code is a `fail` with the error in the outcome's `error` field, as is an agent that does not finish within the trial timeout ("the agent did not finish within N s"). An agent that ends without declaring a final status is a `fail` too ("the agent returned no final status" in the in-process harness, "declared" in process mode); until 2026-12-20 it was `errored`. In strict replay an agent that raises is a divergence ("agent: ..."), unless the recording ended with the same exception after the same steps (docs/ADR/0003-execution-modes.md, addendum 2026-12-23).
- Excluded pairs were dropped without bound. Coverage only requires one counted pair per stratum, so a candidate that errors on half the keys passed on the other half. Now, when either strategy would return pass, the gate checks the excluded share of the candidate trials drawn: if errored plus diverged trials exceed `max_excluded_fraction` of them (10%, `GateSettings.max_excluded_fraction`, not exposed in `flightdeck.toml`), the result is inconclusive with the reason "not a pass: E of N candidate trials were excluded (...), above the bound of 10%". Regression decisions are unaffected: excluded pairs cannot create one.

The bound can only turn passes into inconclusive results, so it cannot raise the false alarm rate, and it lowers the false pass rate. 10% keeps a pass meaningful for the population the counted pairs sample: with at most one key in ten excluded, the candidate's failure to run cannot hide a drop larger than the excluded share. With the simulated model an unchanged agent has no errored trials, so the bound costs nothing there.

### Addendum, 2026-12-20: q1 for any mix of task-level changes

An independent review found that q1 = 9/13 is the smallest q only for a drop spread evenly over tasks with independent outcomes. The gate samples tasks at random, so a candidate that changes tasks unevenly gives pairs whose regression and improvement probabilities, r and i, are averages over tasks, and q = r / (r + i) of the average can fall below 9/13 although the average drop r - i is min_effect. With half the tasks rising from 0.2 to 0.8 and half falling from 1.0 to 0.0 (average drop 0.2), q = 0.62 and the gate passed 0.42 of runs, about twice beta (an uncommitted run of `python -m flightdeck.stats.validate` with q1 = 9/13; superseded). Negative within-pair correlation lowers q too (0.657 at p = 0.5, delta = 0.2, rho = -0.3, pass rate 0.21 in the same uncommitted run).

The fix sizes H1 at the bound that holds for every such case. Since q = 1/2 + (r - i) / (2 (r + i)) and r + i <= 1, an average drop of at least delta gives q >= (1 + delta) / 2, whatever the baseline rates, the correlation and how the drop is spread. So q1 = (1 + delta) / 2 = 0.6 at delta = 0.2 (`worst_case_q1`). The bounds are unchanged: A = log 20 and B = log 0.2. Seventeen regressions in a row now reject (log 20 / log 1.2 = 16.4) and eight improvements in a row reach the no-regression bound (log 0.2 / log 0.8 = 7.2).

The price is cost, not error. Regressions of 0.2 take about 85 to 115 trials on average instead of 50 to 70, and an unchanged agent that does not replay clean takes 49 to 140 trials to pass instead of 49 to 84, with up to 0.16 of such runs inconclusive at the budget instead of at most 0.009. Impact selection is unaffected: an unchanged agent that replays clean still passes at no cost.

E3 now also covers rho = -0.3 and four mixtures of tasks (`MIXTURES` in `stats/validate.py`): three with an average drop of 0.2 that the old q1 failed, and one with an average drop of 0 made of a rise and a fall of 0.2. The tables below are from the run with the new q1.

What a pass bounds, stated exactly:

- Each route alone is bounded by Ville's inequality: the discordant route by beta when q >= q1, which now holds for every average drop of at least min_effect; the no-regression route by beta when the regression-pair rate is at least min_effect, which holds for the same cases since r >= r - i. Together they bound a false pass by 2 beta = 0.40, not by beta. E3 measures the combined rate in every cell and mixture and finds at most 0.073 (upper 95% limit 0.075).
- The bounds assume the next pair is drawn independently of the past. The gate draws without replacement within a round, so the conditional rate of the next pair moves as a round empties; the stated rates are exact for random draws with replacement and measured, not proved, for the gate's order.

The zero-tolerance safety rule (above) fires on any candidate-only duplicate side effect or false confirmation. It is paired, so baseline noise on the same key cannot fire it, but if such events happen at random with rate e in both agents, an unchanged candidate fires it on a pair with probability e (1 - e). With the simulated model these events are deterministic given the fault schedule; with a real model a false alarm from this rule is possible and is not included in alpha. The gate reports the driving trajectories so a reviewer can tell.

## Monte Carlo validation (E3)

`python -m flightdeck.stats.validate --out results/stats-validation.json` simulates 100,000 gate runs per cell. It uses the gate's parameters: alpha 0.05, beta 0.20, min_effect 0.20 (so q1 = 0.6), a budget of 400 candidate trials and seed 20261219. Passes are deferred until `min_pairs_before_pass` = 48 pairs, one round of the default corpus's strata. The pairs are exchangeable in the simulation, so only the count matters. Paired outcomes with margins p and p - delta and correlation rho come from their exact joint distribution; a mixture's pairs come from the average of its strata's joint distributions. The full grid regenerates byte for byte with any number of workers. On a machine shared with other jobs (load average about 20 on 6 cores) it took 155 seconds with 4 workers, timed in the shell and not recorded in the results file.

The verdict rule is printed with the result and stored in `verdict_rule`. The run fails if any delta = 0 cell has a rejection rate above alpha by more than its Monte Carlo 95% half-width (the pre-registered rule). It also fails if any cell with delta >= min_effect has a pass rate above beta by more than its half-width (the amendment of 2026-12-19). Mixtures follow the same rule with their average drop. Values below are from `results/stats-validation.json`. "Mean trials" covers every run, with inconclusive runs counted at the budget. "Mean trials to pass" covers runs that passed.

| p | delta | rho | mixture | discordance | rejection rate | pass rate | mean trials | mean trials to pass | inconclusive |
|---|---|---|---|---|---|---|---|---|---|
| 0.5 | 0 | -0.3 |  | 0.650 | 0.0376 | 0.9364 | 120.1 | 110.6 | 0.0261 |
| 0.5 | 0 | 0 |  | 0.500 | 0.0329 | 0.9079 | 145.9 | 127.6 | 0.0592 |
| 0.5 | 0 | 0.5 |  | 0.250 | 0.0165 | 0.8196 | 169.4 | 121.6 | 0.1639 |
| 0.5 | 0.1 | -0.3 |  | 0.647 | 0.5784 | 0.3167 | 189.3 | 130.6 | 0.1050 |
| 0.5 | 0.1 | 0 |  | 0.500 | 0.7235 | 0.1582 | 208.6 | 131.7 | 0.1183 |
| 0.5 | 0.1 | 0.5 |  | 0.255 | 0.8704 | 0.1041 | 179.2 | 61.8 | 0.0255 |
| 0.5 | 0.2 | -0.3 |  | 0.637 | 0.9812 | 0.0178 | 108.7 | 78.0 | 0.0010 |
| 0.5 | 0.2 | 0 |  | 0.500 | 0.9965 | 0.0034 | 100.9 | 71.6 | 0.0001 |
| 0.5 | 0.2 | 0.5 |  | 0.271 | 0.9906 | 0.0094 | 87.1 | 52.9 | 0.0000 |
| 0.5 | 0.3 | -0.3 |  | 0.620 | 0.9998 | 0.0002 | 63.9 | 51.9 | 0.0000 |
| 0.5 | 0.3 | 0 |  | 0.500 | 1.0000 | 0.0000 | 60.8 | - | 0.0000 |
| 0.5 | 0.3 | 0.5 |  | 0.300 | 0.9994 | 0.0006 | 56.7 | 52.0 | 0.0000 |
| 0.7 | 0 | -0.3 |  | 0.546 | 0.0353 | 0.9180 | 137.6 | 122.4 | 0.0467 |
| 0.7 | 0 | 0 |  | 0.420 | 0.0303 | 0.8788 | 165.4 | 139.5 | 0.0909 |
| 0.7 | 0 | 0.5 |  | 0.210 | 0.0103 | 0.9065 | 120.5 | 93.3 | 0.0832 |
| 0.7 | 0.1 | -0.3 |  | 0.595 | 0.6265 | 0.2588 | 197.5 | 131.7 | 0.1147 |
| 0.7 | 0.1 | 0 |  | 0.460 | 0.7673 | 0.1177 | 211.7 | 131.7 | 0.1150 |
| 0.7 | 0.1 | 0.5 |  | 0.236 | 0.8378 | 0.1466 | 168.4 | 63.6 | 0.0156 |
| 0.7 | 0.2 | -0.3 |  | 0.637 | 0.9813 | 0.0175 | 108.8 | 80.2 | 0.0012 |
| 0.7 | 0.2 | 0 |  | 0.500 | 0.9966 | 0.0033 | 101.0 | 74.2 | 0.0001 |
| 0.7 | 0.2 | 0.5 |  | 0.271 | 0.9904 | 0.0096 | 87.2 | 52.5 | 0.0000 |
| 0.7 | 0.3 | -0.3 |  | 0.675 | 0.9993 | 0.0007 | 65.3 | 58.1 | 0.0000 |
| 0.7 | 0.3 | 0 |  | 0.540 | 1.0000 | 0.0000 | 61.8 | 59.0 | 0.0000 |
| 0.7 | 0.3 | 0.5 |  | 0.316 | 0.9997 | 0.0003 | 56.7 | 50.8 | 0.0000 |
| 0.9 | 0 | 0 |  | 0.180 | 0.0052 | 0.9767 | 82.5 | 75.7 | 0.0181 |
| 0.9 | 0 | 0.5 |  | 0.090 | 0.0001 | 1.0000 | 49.2 | 49.2 | 0.0000 |
| 0.9 | 0.1 | 0 |  | 0.260 | 0.8743 | 0.0967 | 182.0 | 61.7 | 0.0290 |
| 0.9 | 0.1 | 0.5 |  | 0.140 | 0.4006 | 0.5994 | 98.0 | 70.3 | 0.0000 |
| 0.9 | 0.2 | 0 |  | 0.340 | 0.9982 | 0.0018 | 91.4 | 51.4 | 0.0000 |
| 0.9 | 0.2 | 0.5 |  | 0.203 | 0.9599 | 0.0401 | 82.5 | 56.0 | 0.0000 |
| 0.9 | 0.3 | 0 |  | 0.420 | 1.0000 | 0.0000 | 58.8 | 48.0 | 0.0000 |
| 0.6 | 0.2 | 0 | half unchanged at 0.5, half drop 0.4 at 0.7 | 0.540 | 0.9944 | 0.0053 | 103.7 | 72.2 | 0.0003 |
| 0.6 | 0.2 | 0 | half up 0.2 from 0.4, half drop 0.6 at 0.8 | 0.600 | 0.9870 | 0.0123 | 106.8 | 77.3 | 0.0006 |
| 0.6 | 0.2 | 0 | half up 0.6 from 0.2, half drop 1.0 at 1.0 | 0.840 | 0.9216 | 0.0733 | 115.7 | 86.9 | 0.0051 |
| 0.5 | 0 | 0 | half up 0.2 from 0.5, half drop 0.2 at 0.5 | 0.500 | 0.0330 | 0.9067 | 146.1 | 127.6 | 0.0603 |

Five cells are infeasible and listed in `skipped`: p = 0.9 with rho = -0.3 at every delta, and p = 0.9, delta = 0.3, rho = 0.5 (the required P(both pass) falls outside what the margins allow).

What the runs showed:

- Type I error is at most 0.038 in every cell, below alpha.
- With an average drop of at least min_effect, the gate passes at most 0.073 of runs, in the mixture with half the tasks rising from 0.2 to 0.8 and half falling from 1.0 to 0.0; with q1 = 9/13 the same mixture passed 0.42 in an uncommitted run. The verdict is pass.
- Power at delta = 0.2 is at least 0.92 (that mixture) and at least 0.959 in every grid cell. At delta = 0.1, below the minimum effect, it is 0.40 to 0.87 and is reported, not enforced.
- An unchanged agent passes in 49 to 140 candidate trials on average; 48 is the floor. Of runs at delta = 0, 0.82 to 1.00 pass and up to 0.16 end inconclusive at the budget.

## Consequences

- The false alarm rate is controlled at alpha. A false pass at an average drop of min_effect is bounded by 2 beta by proof and measured at most 0.073 (upper 95% limit 0.075) in every cell and mixture, without per-task calibration or an assumption about how the drop is spread over tasks.
- Unchanged agents and null changes pass after at least one full round of strata (48 candidate trials with the default corpus) when they do not replay clean, and some end inconclusive at the budget.
- A pass says the average drop across tasks and fault plans is below min_effect at the stated error rates, not that every task is unaffected. Changes confined to a few strata can pass; the mutant table shows which.
- Sizing q1 for every mix of changes makes the regression test slower than a test sized for an even drop, in exchange for holding the false pass rate whatever the candidate changed.
- The zero-tolerance safety rule's false alarms under a real model are not part of alpha (addendum above).
