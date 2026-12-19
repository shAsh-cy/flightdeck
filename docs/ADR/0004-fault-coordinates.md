# ADR 0004: Fault schedule coordinates use a per-target ordinal

Status: accepted, 2026-12-19. Amends the coordinate list in the design brief.

## Context

The brief defines the fault draw as a function of (plan, seed, subject, task, trial, channel, step, attempt). If `step` is the global step index, any change that adds or removes one earlier step (an extra model call, a re-read) shifts every later fault. Baseline and candidate would then face different faults at the same logical call, which breaks the pairing the regression test relies on and turns harmless changes into apparent regressions.

## Decision

`step` in the fault coordinates is the **target ordinal**: the number of distinct request keys sent to the same target (tool name or model id) earlier in the trial. `attempt` is the occurrence index of the exact request key. Coordinates also include the target name. The draw is

    uniform(plan_hash, seed, subject, task, trial, channel, target, ordinal, attempt, "rule:<i>")

## Consequences

- The third `issue_refund` call faces the same fault in baseline and candidate whatever happened in between.
- I3 holds by construction: no coordinate depends on execution order across trials or on concurrency.
- A retry of an identical request has the same ordinal and a higher attempt, which is what transient and intermittent persistence need.
