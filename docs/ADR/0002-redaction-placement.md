# ADR 0002: Where redaction runs in the pipeline

Status: accepted, 2026-12-19.

## Context

The pipeline has a `redaction` slot before `policy`, `cassette` and `faults`. The `Interceptor` contract has no "modify the request" decision: a stage can forward, respond or fail. Redaction must still keep secrets out of everything written, and request keys must stay stable when the same secret is sent again in replay.

## Decision

Redaction is a pipeline-level transform, not an `Interceptor`:

- Requests: stages after the redaction slot see the redacted request and the request key is computed over it. Upstream receives the original bytes.
- Responses: redacted as they enter the pipeline, before any stage sees them. The client receives the redacted response.

## Why

If the client received unredacted responses while recording, then in replay (which can only serve redacted bytes) an agent that echoes a value from a tool result would send a different request and diverge. Redacting responses for the client in both modes keeps record and replay identical from the agent's point of view, which is what invariant I2 needs. Forwarding original request bytes upstream keeps live dependencies working; replay never forwards.

## Consequences

- An agent that needs a secret returned by a tool sees a placeholder. Recorded in the threat model as a residual risk.
- Deterministic placeholders keyed by a per-repository salt keep keys stable across record and replay.
