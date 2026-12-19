# ADR 0012: Statistical tests of the gate

Status: accepted, 2026-12-19. Amended 2026-12-19: second test (no regression), q1 sized at the worst-case baseline rate, Clopper-Pearson rule for fixed-n.

## Context

The gate decides whether a candidate agent regressed against a baseline. Trial outcomes are binary and noisy, tasks differ widely in difficulty, fault plans change success rates, and every candidate trial costs tokens. The gate must keep its false alarm rate at alpha, pass a regression of the minimum effect with probability at most beta, spend as few trials as it can, and never report `pass` without evidence (I6).

## Decision

### Pairing and the SPRT on discordant pairs

A candidate trial is paired with the baseline trial that has the same task, fault plan, seed and trial index, so both face the same fault schedule. Pairs where both pass or both fail say nothing about which agent is better. Conditional on a pair being discordant, let q be the probability that it is a regression (baseline passed, candidate failed). With no regression q = 0.5, whatever the task's success rate, the fault plan or the within-pair correlation: correlation moves the same mass out of both discordant cells (`flightdeck/stats/correlated.py`). So H0 q = 0.5 has a single null distribution across tasks and plans, which lets one pair of bounds serve the whole gate. This is the sequential form of McNemar's test.

Wald's SPRT tests H0 q = 0.5 against H1 q = q1. After r regressions and i improvements the log likelihood ratio is r log(2 q1) + i log(2 (1 - q1)). The test reaches a decision at the first trial where the LLR reaches A = log((1 - beta) / alpha) (regression) or B = log(beta / (1 - alpha)) (no regression). Wald's inequality bounds the type I error by alpha / (1 - beta); each step is a fixed jump, so the test overshoots the bound and the realised rate is lower.

### q1 from the minimum detectable effect

With baseline success p, candidate success p - delta and independent trials:

- P(regression pair) = p (1 - p + delta)
- P(improvement pair) = (1 - p) (p - delta)
- q(p) = p (1 - p + delta) / (p (1 - p + delta) + (1 - p) (p - delta))

q(p) depends on the baseline rate. The first version sized H1 at a reference rate (p = 0.8, q1 = 8/11). For a true drop of 0.2 at p = 0.5 or 0.7, q is only 0.70, below 8/11, and E3 measured that the test then accepted H0 in 24% of runs, above beta. The gate now sizes H1 at the rate where q is smallest. Setting the derivative of q(p) to zero gives p = (1 + delta) / 2, and

    q1 = (1 + delta)^2 / ((1 + delta)^2 + (1 - delta)^2)

which is 9/13 = 0.692 at delta = 0.2 (`worst_case_q1`). Every baseline rate then gives q >= q1 for a drop of delta under independence, and positive within-pair correlation raises q further (0.869 at p = 0.5 and 0.7 with rho = 0.5). With q1 = 9/13, A = log 16 and B = log(0.2 / 0.95): nine regressions in a row reject, and four improvements in a row accept. `GateConfig.reference_success` no longer affects the test.

### The no-regression test

The discordant-pair SPRT never moves when the candidate behaves like the baseline. An unchanged agent, or a null change, produces few or no discordant pairs and could only end inconclusive. A second test counts every pair. Let r be the probability that a pair is a regression. If the candidate's success rate is lower by delta, then

    P(C fail) = P(B fail, C fail) + P(B pass, C fail) <= P(B fail) + r,   so   r >= P(C fail) - P(B fail) = delta

whatever the baseline rate and whatever the correlation. The test is an SPRT on the indicator "this pair is a regression" with H_reg r = min_effect against H_ok r = min_effect / 4. Its LLR is log L(H_ok) / L(H_reg), with steps log(1/4) per regression pair and log(0.95 / 0.8) per other pair at min_effect = 0.2. It accepts H_ok when the LLR reaches log(1 / beta) = log 5, and it has no boundary for accepting H_reg: failing to accept only means the run continues.

The threshold is exact. For any r >= min_effect, the likelihood ratio is a nonnegative supermartingale: the expected step factor is r (r_ok / r_reg) + (1 - r) (1 - r_ok) / (1 - r_reg), which equals 1 at r = r_reg and falls as r grows. By Ville's inequality, P(the LLR ever reaches log(1 / beta)) <= beta, with any stopping rule and any truncation. Wald's two-boundary value log((1 - alpha) / beta) would only bound this by beta / (1 - alpha) = 0.21, so it is not used. The cost of the exact threshold is under one third of a clean pair. An unchanged candidate reaches it after 10 pairs: log 5 / log(0.95 / 0.8) = 9.4. `packages/flightdeck/tests/stats/test_noregression.py` checks the bound by exact enumeration at r = 0.2, 0.25 and 0.4.

The test only adds pass decisions. Stopping a run early can only remove rejections, so it cannot raise the type I error of the regression test.

### The combined decision

At each paired trial, after the safety rule:

- regression if the discordant-pair SPRT reaches A;
- otherwise pass if the discordant-pair SPRT reaches B or the no-regression test accepts H_ok;
- otherwise continue.

At the budget the result is inconclusive (I6). Regression is checked first, so a step that crosses both is never a pass. `flightdeck/stats/gatetest.py` holds this rule. The gate calls it once per pair, and the Monte Carlo validation calls the same `codes` method on arrays of shape (streams, trials). Both tests share one Bernoulli likelihood-ratio implementation.

A pass can come from either route, so the chance of passing a regression is bounded by the sum of the two routes' error rates, not by beta alone. E3 measures the combined rate directly and must find it at most beta.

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

Errored trials are infrastructure failures and are excluded from both tests and counted in `errored_trials` (I5). A diverged outcome in a live gate run is also an infrastructure problem: it is excluded and counted in `diverged_trials`. Excluded trials still spend budget, because they cost tokens.

### Impact selection and the masking audit

Sequential with impact selection first replays every recorded baseline key against the candidate. A task whose keys all have a recording and all replay without divergence costs no trials. If every task replays clean, the decision is pass with reason "complete replay match". Otherwise the combined test runs over the affected tasks only. The proof covers recorded paths only. The optional masking audit runs the skipped tasks live and compares trajectory hashes. A difference marks the result `masked` and sends that task to the tests. Audit trials are reported in `audit_trials` and are not part of the decision's cost.

## Monte Carlo validation (E3)

`python -m flightdeck.stats.validate --out results/stats-validation.json` simulates 100,000 gate runs per cell. It uses the gate's parameters: alpha 0.05, beta 0.20, min_effect 0.20 (so q1 = 9/13), a budget of 400 candidate trials and seed 20261219. Paired outcomes with margins p and p - delta and correlation rho come from their exact joint distribution. The full grid regenerates byte for byte with any number of workers. On a machine shared with other jobs (load average about 24 on 6 cores) it took 34 seconds.

The verdict rule is printed with the result and stored in `verdict_rule`. The run fails if any delta = 0 cell has a rejection rate above alpha by more than its Monte Carlo 95% half-width (the pre-registered rule). It also fails if any cell with delta >= min_effect has a pass rate above beta by more than its half-width (the amendment of 2026-12-19). Half-widths are at most 0.0013 for rejection rates in delta = 0 cells and 0.0024 for pass rates in delta >= 0.2 cells. Values below are from `results/stats-validation.json`. "Mean trials" covers every run, with inconclusive runs counted at the budget. "Mean trials to pass" covers runs that passed.

| p | delta | rho | discordance | rejection rate | pass rate | mean trials | mean trials to pass | inconclusive |
|---|---|---|---|---|---|---|---|---|
| 0.5 | 0 | 0 | 0.500 | 0.0461 | 0.9538 | 37.5 | 36.5 | 0.0000 |
| 0.5 | 0 | 0.5 | 0.250 | 0.0361 | 0.9614 | 53.1 | 50.2 | 0.0024 |
| 0.5 | 0.1 | 0 | 0.500 | 0.3774 | 0.6218 | 62.9 | 52.7 | 0.0008 |
| 0.5 | 0.1 | 0.5 | 0.255 | 0.6588 | 0.3375 | 81.8 | 34.3 | 0.0037 |
| 0.5 | 0.2 | 0 | 0.500 | 0.8470 | 0.1530 | 53.2 | 33.9 | 0.0000 |
| 0.5 | 0.2 | 0.5 | 0.271 | 0.9004 | 0.0995 | 44.3 | 15.1 | 0.0000 |
| 0.5 | 0.3 | 0 | 0.500 | 0.9782 | 0.0218 | 34.5 | 16.7 | 0.0000 |
| 0.5 | 0.3 | 0.5 | 0.300 | 0.9645 | 0.0355 | 28.9 | 12.3 | 0.0000 |
| 0.7 | 0 | 0 | 0.420 | 0.0451 | 0.9548 | 43.6 | 42.3 | 0.0001 |
| 0.7 | 0 | 0.5 | 0.210 | 0.0279 | 0.9691 | 47.6 | 44.6 | 0.0030 |
| 0.7 | 0.1 | 0 | 0.460 | 0.4269 | 0.5716 | 68.9 | 56.1 | 0.0015 |
| 0.7 | 0.1 | 0.5 | 0.236 | 0.6410 | 0.3564 | 77.1 | 30.1 | 0.0027 |
| 0.7 | 0.2 | 0 | 0.500 | 0.8465 | 0.1535 | 53.2 | 33.9 | 0.0000 |
| 0.7 | 0.2 | 0.5 | 0.271 | 0.8997 | 0.1003 | 44.4 | 15.0 | 0.0000 |
| 0.7 | 0.3 | 0 | 0.540 | 0.9681 | 0.0319 | 35.1 | 18.9 | 0.0000 |
| 0.7 | 0.3 | 0.5 | 0.316 | 0.9693 | 0.0307 | 29.7 | 12.2 | 0.0000 |
| 0.9 | 0 | 0 | 0.180 | 0.0186 | 0.9800 | 38.1 | 36.1 | 0.0015 |
| 0.9 | 0 | 0.5 | 0.090 | 0.0008 | 0.9992 | 16.8 | 16.8 | 0.0000 |
| 0.9 | 0.1 | 0 | 0.260 | 0.6563 | 0.3393 | 82.6 | 35.5 | 0.0044 |
| 0.9 | 0.1 | 0.5 | 0.140 | 0.3483 | 0.6517 | 42.6 | 28.0 | 0.0000 |
| 0.9 | 0.2 | 0 | 0.340 | 0.9301 | 0.0699 | 49.4 | 16.4 | 0.0000 |
| 0.9 | 0.2 | 0.5 | 0.203 | 0.8219 | 0.1781 | 38.0 | 17.7 | 0.0000 |
| 0.9 | 0.3 | 0 | 0.420 | 0.9846 | 0.0154 | 32.8 | 12.0 | 0.0000 |

The cell p = 0.9, delta = 0.3, rho = 0.5 is infeasible: the required P(both pass) of 0.613 exceeds the candidate margin 0.6. It is listed in `skipped`. `StatsCell` has no pass-rate fields, so `pass_rate` and `mean_trials_to_pass` are extra keys in each cell; decoders ignore them.

What the runs showed:

- Type I error is at most 0.046 in every cell, below alpha. The no-regression route lowers it where pairs are mostly concordant (0.0008 at p = 0.9, rho = 0.5), because those runs now pass early instead of wandering.
- With a true drop of at least min_effect, the gate passes at most 0.178 of runs (p = 0.9, delta = 0.2, rho = 0.5). There the regression-pair rate is just above 0.2, which is the boundary of the no-regression test. Elsewhere it passes 0.015 to 0.153 of runs. The verdict is pass.
- An unchanged agent passes in 17 to 50 candidate trials on average, depending on the baseline rate and correlation. The more concordant its pairs, the sooner it passes. Before this amendment it could only end inconclusive.
- Power at delta = 0.2 is at least 0.82 in every cell. At delta = 0.1, below the minimum effect, power is 0.35 to 0.66 and is reported, not enforced.

## Consequences

- The false alarm rate is controlled at alpha, and the false pass rate at the minimum effect is at most beta, for every success rate and correlation in the grid, without per-task calibration.
- Unchanged agents and null changes pass after a few dozen trials when they do not replay clean.
- Sizing q1 at the worst case makes the regression test a little slower near p = 0.8 than a test sized there, in exchange for holding beta at every baseline rate.
- Negative within-pair correlation would lower q below q1. Pairing on a shared fault schedule makes positive correlation the expected case, and the grid does not cover negative values.
