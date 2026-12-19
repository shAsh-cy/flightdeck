"""H2: every outcome reaches the model as a ToolEnvelope; failures as error envelopes."""

from __future__ import annotations

from flightdeck_subjects.agents.loop.convert import ResultView
from flightdeck_subjects.agents.loop.outcomes import CallOutcome, Failure
from flightdeck_subjects.contracts import ToolEnvelope


def error_envelope(failure: Failure) -> ToolEnvelope:
    error = {"kind": failure.kind, "message": failure.message, "retry_after_s": failure.retry_after_s}
    return ToolEnvelope(ok=False, error=error)


def envelope_for(outcome: CallOutcome, view: ResultView) -> ToolEnvelope:
    if isinstance(outcome, Failure):
        return error_envelope(outcome)
    return ToolEnvelope(ok=True, result=view.convert(outcome.result), complete=outcome.complete)
