"""What one side leaves out, told where the other side goes on.

The steps themselves show what was done. A retry that was not made, a call the harness
refused before it reached the server and a run that ends early leave no step behind, so a
reader of the steps alone cannot see why the runs part. Each is read from the recorded
steps, never from the id or the description of the change.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Final

from flightdeck.contracts.cassette import FinalStatusValue
from flightdeck.contracts.results import StepKind, StepStatus
from flightdeck.report.alignment import Alignment
from flightdeck.report.differences import step_pairs
from flightdeck.report.steps_text import REPLY_LIMIT, failed_attempt
from flightdeck.report.text import as_list, as_mapping, decode_json, shorten
from flightdeck.report.views import StepFacts, Trajectory

_FAILURES: Final[Mapping[str, str]] = {
    "timeout": "timed out",
    "timeout_before_commit": "timed out",
    "timeout_after_commit": "timed out",
    "rate_limit": "was rate-limited",
    "server_error": "met a server error",
    "malformed": "came back malformed",
}


@dataclass(frozen=True, slots=True)
class Omission:
    """Told right after the step ``after`` of this side, or right before the step ``before`` of
    the other side; one of them is set."""

    side: int
    """0 for the baseline, 1 for the candidate."""
    text: str
    after: int | None = None
    before: int | None = None


@dataclass(frozen=True, slots=True)
class _Side:
    at: int
    name: str
    own: Trajectory
    other: Trajectory
    twin: Mapping[int, int]
    """The step of this side described together with a step of the other side."""


def _call(step: StepFacts) -> str:
    return "the model call" if step.view.kind is StepKind.MODEL_CALL else f"the call to {step.view.title}"


def _failure(step: StepFacts) -> str:
    known = (_FAILURES.get(mark.operator) for mark in step.view.faults)
    return next((words for words in known if words is not None), "failed")


def _same_call(one: StepFacts, two: StepFacts) -> bool:
    return (one.view.kind, one.view.title) == (two.view.kind, two.view.title)


def _missing_retries(side: _Side) -> Iterator[Omission]:
    """The other side tries a failed call again; this side met the same failure and does not."""
    paired = set(side.twin.values())
    told: set[int] = set()
    for index in range(len(side.other.steps)):
        failed = None if index in paired else failed_attempt(side.other, index)
        own = next((mine for mine, theirs in side.twin.items() if theirs == failed), None)
        if own is None or own in told:
            continue
        step, later = side.own.steps[own], side.own.steps[own + 1 :]
        if step.view.status is StepStatus.OK or any(_same_call(step, other) for other in later):
            continue
        told.add(own)
        text = f"The {side.name} does not retry {_call(step)} that {_failure(step)}"
        yield Omission(side.at, text, before=index)


def _refused_calls(messages: list[object]) -> Iterator[tuple[str, str]]:
    """(tool, reason) of the calls of the latest turn whose result is a refusal or a failure."""
    names: dict[object, str] = {}
    refused: list[tuple[object, str]] = []
    for message in map(as_mapping, messages):
        if message.get("role") == "assistant":
            calls = [as_mapping(call) for call in as_list(message.get("tool_calls"))]
            names = {call.get("id"): str(as_mapping(call.get("function")).get("name")) for call in calls}
            refused = []
        content = message.get("content")
        result = as_mapping(decode_json(content)) if isinstance(content, str) else {}
        reason = as_mapping(result.get("error")).get("message")
        if message.get("role") == "tool" and result.get("ok") is False and isinstance(reason, str):
            refused.append((message.get("tool_call_id"), reason))
    return ((names[call], reason) for call, reason in refused if call in names)


def _refusals(trajectory: Trajectory) -> Iterator[tuple[int, tuple[str, str]]]:
    """(the model step that made the call, (tool, reason)) for each call that failed without a
    tool step: the harness refused it, the server never saw it."""
    asked, asked_length, called = -1, -1, set[str]()
    for index, step in enumerate(trajectory.steps):
        if step.view.kind is StepKind.TOOL_CALL:
            called.add(step.view.title)
        if step.view.kind is not StepKind.MODEL_CALL:
            continue
        messages = as_list(step.sent.get("messages"))
        if len(messages) != asked_length and asked >= 0:
            yield from ((asked, call) for call in _refused_calls(messages) if call[0] not in called)
        # A model call sent again after a failure asks the same thing: it is the same turn.
        called = set() if len(messages) != asked_length else called
        asked, asked_length = index, len(messages)


def _harness_refusals(side: _Side) -> Iterator[Omission]:
    shared = {call for _, call in _refusals(side.other)}
    found = [(index, call) for index, call in _refusals(side.own) if call not in shared]
    counts = Counter(call for _, call in found)
    first = {call: index for index, call in reversed(found)}
    for (tool, reason), index in first.items():
        times = counts[tool, reason]
        often = {1: "", 2: " twice"}.get(times, f" {times} times")
        text = (
            f"The harness refuses the {side.name}'s call to {tool}{often}, so it never reaches the "
            f"server: {shorten(reason, REPLY_LIMIT)}"
        )
        yield Omission(side.at, text, after=index)


def _early_end(side: _Side) -> Iterator[Omission]:
    steps = side.own.steps
    if not steps or side.own.manifest.outcome.final_status is not FinalStatusValue.MISSING:
        return
    calls = sum(step.view.kind is StepKind.MODEL_CALL for step in steps)
    count = "1 model call" if calls == 1 else f"{calls} model calls"
    text = f"The {side.name} stops here after {count}, without a final status"
    yield Omission(side.at, text, after=len(steps) - 1)


def omissions(base: Trajectory, cand: Trajectory, alignment: Alignment) -> tuple[Omission, ...]:
    pairs = tuple(step_pairs(base, cand, alignment))
    sides = (
        _Side(0, "baseline", base, cand, dict(pairs)),
        _Side(1, "candidate", cand, base, {c: b for b, c in pairs}),
    )
    finders = (_missing_retries, _harness_refusals, _early_end)
    return tuple(omission for side in sides for find in finders for omission in find(side))
