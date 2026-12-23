# ADR 0019: Where the gate's baseline comes from

Status: accepted, 2026-12-23.

## Context

`flightdeck gate --baseline loop --candidate loop` is how a change to an agent is checked. Both names resolved to the working tree, so both sides ran the changed code. With `mutants/patches/M05.patch` applied to `subjects/` the command answered `pass` under all three strategies, with the same 17 false confirmations on each side. The mutant suite did not show this, because its workers already took the baseline's outcomes from the recorded corpus.

The same command on an unchanged fresh clone reported 0 of 24 tasks replayed clean and ran 48 trials. Impact selection asks for the baseline's stored outcome before it replays a task, and a fresh clone has an empty run store.

Tier 2 of the mutant suite had a related fault: it paired the local model's trials with outcomes recorded from `simulated-v1`.

## Decision

- The candidate is the working tree. When the baseline names the agent that recorded the baseline corpus, its outcomes are the ones in the corpus manifests. Agents are matched by name, not by code identity: the point is that the code may have changed since.
- The manifests are read on every gate run. The run store is not consulted for a recorded baseline, so an empty or outdated store changes nothing.
- A recording is used only when its provider identity (provider, model and response-shaping settings) and model are the ones the run asks for. Otherwise the gate stops with an error naming both and the command that records a matching corpus. Comparing across models would measure the model.
- A corpus with trajectories from more than one version of the baseline agent is refused, since it is not one baseline.
- A gate key without a recorded pass or fail is an errored pair (I5). It is never filled in by running the working tree under the baseline's name.
- An agent with no recording may be the baseline live, as in `graph` against `loop`. Impact selection then proves nothing by replay, because the corpus belongs to another agent, so no task counts as replayed clean. An agent with no recording is not compared with itself.
- The result says which of the two was used, at the end of `reason`.
- The simulated model's corpus is `sim`. Any other provider's is `<provider>-<model>`, for the public command and for the mutant suite alike. The mutant suite keeps a copy of it in the run store for its workers and imports it again when the two differ.

## Consequences

- An unchanged agent passes with every task replayed clean, 0 trials and 0 tokens, in a fresh clone too.
- After an intended behaviour change is accepted, the corpus has to be recorded again (`make corpus`); until then the gate keeps comparing with the old version.
- `make mutants-local` needs a corpus recorded with the local model first. It stops at once and prints the command.
- Baseline outcomes are one recorded sample per key, reused by every gate run against that corpus. ADR 0012 pairs trials by key, so its error rates are unchanged for one run, but repeated runs against one corpus share the baseline's luck.
