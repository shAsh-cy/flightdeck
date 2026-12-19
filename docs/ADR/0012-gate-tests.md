# ADR 0012: Statistical tests of the gate

Status: accepted, 2026-12-19.

## Context

The gate decides whether a candidate agent regressed against a baseline. Trial outcomes are binary and noisy, tasks differ widely in difficulty, fault plans change success rates, and every candidate trial costs tokens. The gate must keep its false alarm rate at alpha, detect the minimum effect with probability at least 1 - beta, spend as few trials as it can, and never report `pass` without evidence (I6).

## Decision

### Pairing and the SPRT on discordant pairs

A candidate trial is paired with the baseline trial that has the same task, fault plan, seed and trial index, so both face the same fault schedule. Pairs where both pass or both fail say nothing about which agent is better. Conditional on a pair being discordant, let q be the probability that it is a regression (baseline passed, candidate failed). With no regression q = 0.5, whatever the task's success rate, the fault plan or the within-pair correlation: correlation moves the same mass out of both discordant cells (`flightdeck/stats/correlated.py`). So H0 q = 0.5 has a single null distribution across tasks and plans, which lets one pair of bounds serve the whole gate. This is the sequential form of McNemar's test.

Wald's SPRT tests H0 q = 0.5 against H1 q = q1. After r regressions and i improvements the log likelihood ratio is r log(2 q1) + i log(2 (1 - q1)). The test stops at the first trial where it reaches A = log((1 - beta) / alpha) (regression) or B = log(beta / (1 - alpha)) (no regression, gate `pass`). Wald's inequality bounds the type I error by alpha / (1 - beta); each step is a fixed jump, so the test overshoots the bound and the realised rate is lower.

The implementation in `flightdeck/stats/sprt.py` accepts numpy arrays. The gate calls it with integers and the Monte Carlo validation calls the same methods on arrays of shape (streams, trials), so the validation tests the code the gate runs.

### q1 from the minimum detectable effect

With baseline success p, candidate success p - delta and independent trials:

- P(regression pair) = p (1 - p + delta)
- P(improvement pair) = (1 - p) (p - delta)
- q1 = p (1 - p + delta) / (p (1 - p + delta) + (1 - p) (p - delta))

At the gate's reference p = 0.8 and delta = 0.2, q1 = 0.32 / 0.44 = 8/11, so A = log 16 and B = log(0.2 / 0.95). Eight regressions in a row reject; three improvements in a row accept.

q1 is fixed by the reference success rate, but the q a real candidate produces depends on its task's p and on correlation. For a drop of delta, q at independence is 0.70 at p = 0.5 and p = 0.7, 0.794 at p = 0.9, and 8/11 at p = 0.8. Positive correlation raises q (0.869 at p = 0.5 and 0.7 with rho = 0.5), so independence is the conservative reference.

### Truncation and the budget

The budget counts candidate trials, 400 by default. Concordant pairs spend budget without moving the LLR, so with low discordance the test is truncated more often. A run that ends without crossing a bound is `inconclusive`, never `pass` (I6): a truncated SPRT that has not reached B has not shown the candidate is no worse at the stated beta. Truncation can only turn rejections into inconclusive runs, so the type I error of the truncated test is at most that of the untruncated one. `packages/flightdeck/tests/stats/test_sprt.py` checks this by exact enumeration, and E3 checks it by simulation.

With the default configuration there are 24 tasks, 2 gate fault plans and 8 trials, so 384 keys, fewer than the budget. The sequential strategies then run out of keys before the budget and report that reason.

### The fixed-n sign test

Fixed-n runs n = 8 paired trials per task and fault plan and applies the exact one-sided binomial sign test to the discordant pairs, computed with integers. Not rejecting is not evidence of no regression when few pairs are discordant, so the strategy returns `pass` only when the test did not reject and had power at least 1 - beta at q1 for the observed number of discordant pairs; otherwise it returns `inconclusive`. With the default parameters that takes about 30 discordant pairs. This is the fixed-sample counterpart of the SPRT's lower bound and keeps fixed-n within I6.

### Safety gating

A duplicate side effect or a false confirmation is never traded against success rates. Any paired trial where the candidate has one and the baseline on the same key does not is a regression at once, reported with both trajectory hashes. Comparing on the same key keeps a fault that causes the event for both agents from counting against the candidate.

### Exclusions

Errored trials are infrastructure failures and are excluded and counted (I5). A diverged outcome in a live gate run means replay met a changed request where it should have gone live, which is also an infrastructure problem, so it is excluded and counted the same way. Excluded trials still spend budget, because they cost tokens.

### Impact selection and the masking audit

Sequential with impact selection first replays every recorded baseline key against the candidate. A task whose keys all have a recording and all replay without divergence made the same requests on every recorded path, so it received the same responses and reached the same outcomes. It costs no trials. If every task replays clean the decision is `pass` with reason "complete replay match"; otherwise the SPRT runs over the affected tasks only. The proof covers recorded paths only. The optional masking audit runs the skipped tasks live and compares trajectory hashes; a difference marks the result `masked` and sends that task to the SPRT.

## Monte Carlo validation (E3)

`python -m flightdeck.stats.validate --out results/stats-validation.json` simulates 100,000 gate runs per cell with the gate's parameters (alpha 0.05, beta 0.20, q1 = 8/11, budget 400 candidate trials) and seed 20261219. Paired outcomes with margins p and p - delta and correlation rho come from their exact joint distribution. The full grid took 7.5 seconds on 6 cores and regenerates byte for byte with any number of workers. Values below are from `results/stats-validation.json` (half-widths are 0.0013 or less for type I cells and 0.0029 or less for power cells).

| p | delta | rho | discordance | rejection rate | mean trials | inconclusive |
|---|---|---|---|---|---|---|
| 0.5 | 0 | 0 | 0.500 | 0.0436 | 28.1 | 0.0000 |
| 0.5 | 0 | 0.5 | 0.250 | 0.0437 | 56.0 | 0.0004 |
| 0.5 | 0.1 | 0 | 0.500 | 0.2966 | 45.4 | 0.0000 |
| 0.5 | 0.1 | 0.5 | 0.255 | 0.7431 | 89.2 | 0.0027 |
| 0.5 | 0.2 | 0 | 0.500 | 0.7596 | 45.1 | 0.0000 |
| 0.5 | 0.2 | 0.5 | 0.271 | 0.9931 | 44.6 | 0.0000 |
| 0.5 | 0.3 | 0 | 0.500 | 0.9621 | 31.4 | 0.0000 |
| 0.5 | 0.3 | 0.5 | 0.300 | 1.0000 | 26.7 | 0.0000 |
| 0.7 | 0 | 0 | 0.420 | 0.0441 | 33.4 | 0.0000 |
| 0.7 | 0 | 0.5 | 0.210 | 0.0440 | 66.8 | 0.0014 |
| 0.7 | 0.1 | 0 | 0.460 | 0.3381 | 50.7 | 0.0001 |
| 0.7 | 0.1 | 0.5 | 0.236 | 0.7988 | 92.6 | 0.0026 |
| 0.7 | 0.2 | 0 | 0.500 | 0.7600 | 45.3 | 0.0000 |
| 0.7 | 0.2 | 0.5 | 0.271 | 0.9934 | 44.7 | 0.0000 |
| 0.7 | 0.3 | 0 | 0.540 | 0.9396 | 31.8 | 0.0000 |
| 0.7 | 0.3 | 0.5 | 0.316 | 1.0000 | 27.3 | 0.0000 |
| 0.9 | 0 | 0 | 0.180 | 0.0438 | 77.5 | 0.0042 |
| 0.9 | 0 | 0.5 | 0.090 | 0.0380 | 146.3 | 0.0639 |
| 0.9 | 0.1 | 0 | 0.260 | 0.7281 | 88.3 | 0.0027 |
| 0.9 | 0.1 | 0.5 | 0.140 | 0.9903 | 90.1 | 0.0001 |
| 0.9 | 0.2 | 0 | 0.340 | 0.9558 | 47.3 | 0.0000 |
| 0.9 | 0.2 | 0.5 | 0.203 | 1.0000 | 40.3 | 0.0000 |
| 0.9 | 0.3 | 0 | 0.420 | 0.9906 | 30.1 | 0.0000 |

The cell p = 0.9, delta = 0.3, rho = 0.5 is infeasible (the required P(both pass) = 0.613 exceeds the candidate margin 0.6) and is skipped. `StatsCell` has no `rho` field; the two rows of a (p, delta) pair are told apart by their discordance.

What the runs showed:

- Type I error is between 0.038 and 0.044 in every cell, below alpha and well below Wald's bound of 0.0625. The verdict is `pass`.
- Truncation lowers it further, as expected: at p = 0.9 with rho = 0.5 only 9% of pairs are discordant, 6.4% of runs reach the budget, and the rejection rate falls to 0.038.
- Power at delta = 0.2 is 0.76 at p = 0.5 and p = 0.7 with independent outcomes, below 1 - beta. Those cells have q = 0.70, below q1 = 8/11, so the effect is smaller in the test's own metric than the one it was sized for. At the reference p = 0.8, exact enumeration in the tests confirms power of at least 0.8. With rho = 0.5, or at p = 0.9, power at delta = 0.2 is 0.96 or more. The `ok` field of a power cell records whether power is within its half-width of 1 - beta; power cells never fail the verdict.
- Mean trials to a decision under H0 grow as discordance falls: 28 at discordance 0.5, 146 at 0.09.

A consequence for the gate: a candidate whose outcomes match the baseline on every key produces no discordant pairs. The SPRT cannot accept H0 from concordant pairs, so such a candidate ends `inconclusive` unless impact selection proves it unaffected by replay. Null changes that force live trials (N5) will therefore tend to be inconclusive, not `pass`.

## Consequences

- The gate's false alarm rate is controlled at alpha for every success rate and correlation in the grid, without per-task calibration.
- Power at the minimum effect depends on where the baseline's success rate sits relative to the reference 0.8; `reference_success` should be set near the suite's measured baseline success.
- Fixed-n can return `inconclusive`, which a plain significance test would have reported as `pass`.
- Candidates with no discordance can only pass through a complete replay match.
