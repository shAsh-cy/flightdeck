# ADR 0004: Fault schedule coordinates use a per-target ordinal

Status: accepted, 2026-12-19. Changes the coordinate list of the first design.

## Context

The first design defined the fault draw as a function of (plan, seed, subject, task, trial, channel, step, attempt). If `step` is the global step index, any change that adds or removes one earlier step (an extra model call, a re-read) shifts every later fault. Baseline and candidate would then face different faults at the same logical call, which breaks the pairing the regression test relies on and turns harmless changes into apparent regressions.

## Decision

`step` in the fault coordinates is the **target ordinal**: the number of distinct request keys sent to the same target (tool name or model id) earlier in the trial. `attempt` is the occurrence index of the exact request key. Coordinates also include the target name. The draw is

    uniform(plan_hash, seed, subject, task, trial, channel, target, ordinal, attempt, "rule:<i>")

## Consequences

- The third `issue_refund` call faces the same fault in baseline and candidate whatever happened in between.
- I3 holds by construction: no coordinate depends on execution order across trials or on concurrency.
- A retry of an identical request has the same ordinal and a higher attempt, which is what transient and intermittent persistence need.

## Addendum, 2026-12-20: the replayed prefix of a branch

In replay-then-live the cassette stage answers the replayed prefix before the fault stage sees it. A branch that started after k replayed calls to a target numbered its first live call 0 instead of k, a permanent fault that fired in the prefix stopped applying, a rate-limit window opened there was forgotten, and stale reads had no history: the live suffix faced other faults than the same calls in a live run.

The runner now hands every step the cassette serves to the fault stage of its channel (`FaultStage.observe_served`, through the cassette stage's `on_served` hook), before the virtual clock moves past the step. The stage takes the decision again, which gives the recorded one because the prefix matched exactly, and updates its state as if the call had passed through it: ordinals, permanent faults, rate-limit windows and stale-read history. Whether a post-commit operator applied is read from the faults recorded on the step. One gap remains: a response that a fault changed is not kept for stale reads, because the untouched response was never recorded, so a stale read in the suffix that would serve such a response does not fire.
