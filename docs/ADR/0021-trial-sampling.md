# ADR 0021: Sampling settings of trials with a real model

Status: accepted, 2026-12-23.

## Context

The reliability figures (pass^k) and the gate treat the trials of one task as separate samples of the agent. The agents send temperature 0 and seed 0 on every request, and nothing told the model which trial it was answering. With a real model the eight clean trials of a task would therefore repeat one another: pass^8 would say no more than pass^1, and the gate would count repeats as evidence. The simulated model does not have this problem, because it draws from the trial's own coordinates.

## Decision

- For every provider that is not simulated, each trial sends its own `seed`, derived with `flightdeck.canonical.seeds` from the run seed and the trial index. It does not depend on the task, the fault plan or the agent, so the two sides of a gate pair use the same seed.
- The temperature is 0.7 by default. At temperature 0 decoding is greedy and a seed changes nothing. 0.7 is a common setting for chat models and leaves room for variation without making tool calls erratic; it has not been tuned here. `extra_body.temperature` in the provider's configuration replaces it. `extra_body.seed` is refused, since it would make all trials equal again.
- The settings are put into the request on its way to the provider, after it was keyed and recorded, as `extra_body` already is. The agent needs no change, and any agent under test gets them. The cassette's request shows what the agent sent; the manifest's provider identity covers the temperature and the per-trial seed, so an older recording made without them is not taken for a match.
- The simulated provider does not pass through this code. Its requests, its provider identity and `cassettes/sim` are unchanged.
- The judge (`flightdeck judge`) keeps temperature 0 and its fixed seed: it is asked once per trajectory.

The same per-trial layer bounds the time a trial may spend in provider calls at 90% of `trial_timeout_s`. A trial that reaches it is `errored` (I5) and retried by `--resume`. Before, a slow provider ran into the trial timeout, which counts as a failure of the agent.

## Consequences

- E4a was pre-registered at temperature 0. docs/EXPERIMENTS.md has a dated amendment; no trial of it had been run.
- A provider that ignores `seed` still gives separate samples at 0.7, but a live run cannot be repeated exactly. Replay does not depend on either.
- pass^k from a real model now measures the agent with a sampling model. Someone who deploys at temperature 0 should set `extra_body.temperature = 0` and read pass^8 as a repeat of one sample.
