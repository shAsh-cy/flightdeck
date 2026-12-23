"""Narration: the aligned trajectories told step by step, from templates (ADR 0011).

Nothing here is written per scenario. Each alignment row becomes events chosen by
the step kind, the faults recorded on it and whether the two sides agree:

- consecutive matching rows with the same responses: "Steps 1 to 4 match: ...";
- a fault both sides met: "Step 5: the fault plan withholds the response ...", once, and
  what came back is then the fault's and is not quoted as a model's or a tool's answer;
- two answers that differ: the JSON fields that differ with both values, or excerpts cut
  around the first difference;
- inside a run of differences, the two sides are aligned again by step kind and
  title, so a call both sides made is described once with what differs, and a
  step only one side made is told as that side's action and what came back;
- a retry one side does not make, a call the harness refused and a run that ends early leave
  no step, so they are told before the step the other side goes on with (omissions.py);
- where only one side waited before a step, both virtual send times are told first;
- two model requests that read the same are told apart by what differs in them
  (request_notes.py): the tools offered, an earlier message, a setting;
- consecutive events with the same wording are merged into one, with the range
  of steps and a count, so a storm of identical retries is one sentence.

Steps are numbered from 1 within each trajectory, as the diff view's cards are: "Step 7"
when both sides are at the same position, "Baseline step 7, candidate step 8" when not.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import groupby
from typing import Final

from flightdeck.contracts.results import AlignedRow, AlignOp, FaultMark, NarrationStep, StepKind
from flightdeck.report.alignment import Alignment
from flightdeck.report.differences import json_differences, regroup
from flightdeck.report.fault_text import fault_action
from flightdeck.report.fields import ABSENT, FieldDifference, fields_clause
from flightdeck.report.omissions import Omission, omissions
from flightdeck.report.request_notes import answer_note, request_note
from flightdeck.report.steps_text import (
    REPLY_LIMIT,
    attempt_sentence,
    faults_clause,
    previous_attempt,
    reply,
    sent_phrase,
    step_sentence,
    tool_sentence,
    wait_before,
)
from flightdeck.report.text import ELLIPSIS, compact, windows
from flightdeck.report.views import StepFacts, Trajectory

BASELINE: Final[str] = "baseline"
CANDIDATE: Final[str] = "candidate"
MAX_ARGUMENT_DIFFS: Final[int] = 3
_ABSENT: Final = object()


At = tuple[int | None, int | None]
"""The step index in the baseline and in the candidate; None on the side without the step."""


@dataclass(frozen=True, slots=True)
class Event:
    row: int
    at: At
    body: str
    style: str
    """"match", "numbered" ("Step 5: ..."), "side" ("The baseline ...") or "plain" (no step)."""
    aside: str = ""
    """The part of the body that explains a difference, told only where it is new."""


def _side_label(side: str, first: int, last: int, *, start: bool) -> str:
    name = side.capitalize() if start else side
    if first == last:
        return f"{name} step {first + 1}"
    return f"{name} steps {first + 1} to {last + 1}"


def step_label(first: At, last: At) -> str:
    """ "Step 7", "Steps 1 to 6", or each side's own numbers where they differ."""
    (b1, c1), (b2, c2) = first, last
    if b1 is not None and b2 is not None and (b1, b2) == (c1, c2):
        return f"Step {b1 + 1}" if b1 == b2 else f"Steps {b1 + 1} to {b2 + 1}"
    parts = []
    if b1 is not None and b2 is not None:
        parts.append(_side_label(BASELINE, b1, b2, start=True))
    if c1 is not None and c2 is not None:
        parts.append(_side_label(CANDIDATE, c1, c2, start=not parts))
    return ", ".join(parts)


def _sentence(text: str) -> str:
    """``text`` with a full stop, unless it ends in the ellipsis of a cut excerpt."""
    return text if text.endswith(ELLIPSIS) else f"{text}."


def _render(first: Event, last: Event, count: int) -> str:
    label = step_label(first.at, last.at)
    body = first.body
    if first.style == "side":
        # The label names the side already: "Baseline step 5: retries ...".
        for side in (BASELINE, CANDIDATE):
            body = body.removeprefix(f"The {side} ")
    lower = f"{body[0].lower()}{body[1:]}" if body else ""
    if first.style == "plain":
        return _sentence(body)
    if first.style == "match":
        if count == 1:
            return f"{label} matches: the same request got the same response."
        return f"{label} match: the same requests got the same responses."
    if count > 1:
        return _sentence(f"{label}, {count} times: {lower}")
    if first.style == "numbered":
        return _sentence(f"{label}: {first.body}")
    return _sentence(f"{label}: {lower}")


def merge(events: Sequence[Event]) -> tuple[NarrationStep, ...]:
    """Consecutive events with the same wording become one sentence."""
    steps = []
    for _, group in groupby(events, key=lambda event: (event.style, event.body)):
        members = list(group)
        steps.append(NarrationStep(row=members[0].row, text=_render(members[0], members[-1], len(members))))
    return tuple(steps)


def _target(step: StepFacts) -> str:
    return "the model" if step.view.kind is StepKind.MODEL_CALL else step.view.title


def _side_clause(side: str, step: StepFacts, text: str) -> str:
    """What one side got: the fault plan's doing when a fault met the step, else ``text``."""
    if step.view.faults:
        return f"for the {side} {faults_clause(step)}"
    if step.view.kind is StepKind.MODEL_CALL:
        return f"the {side}'s model answers {text}"
    return f"the {side} gets {text}"


def _answers(base: StepFacts, cand: StepFacts) -> str:
    """Both sides' different answers: by JSON field, or as excerpts around the difference."""
    met = base.view.faults or cand.view.faults
    fields = () if met else json_differences(base, cand)
    if fields:
        return f"the responses differ: {fields_clause(fields)}"
    left, right = windows(base.response, cand.response, REPLY_LIMIT)
    return f"{_side_clause(BASELINE, base, left)}; {_side_clause(CANDIDATE, cand, right)}"


@dataclass(frozen=True, slots=True)
class _Pair:
    row: int
    base: Trajectory
    cand: Trajectory
    bi: int
    ci: int

    @property
    def at(self) -> At:
        return (self.bi, self.ci)

    def steps(self) -> tuple[StepFacts, StepFacts]:
        return self.base.steps[self.bi], self.cand.steps[self.ci]

    def shared(self) -> tuple[FaultMark, ...]:
        """The faults of the step when both sides met the same ones, else none: told once."""
        b, c = (step.view.faults for step in self.steps())
        return b if b == c else ()

    def retrying(self) -> bool:
        return bool(previous_attempt(self.base, self.bi) or previous_attempt(self.cand, self.ci))


def _fault_events(pair: _Pair) -> list[Event]:
    """The faults both sides met at this step."""
    received = pair.steps()[0].received
    return [
        Event(pair.row, pair.at, f"the fault plan {fault_action(mark, received)}", "numbered")
        for mark in pair.shared()
    ]


def _time_events(pair: _Pair) -> list[Event]:
    """When each side sent the step, told where one side waited and the other did not. Later
    steps keep the offset, which is that same wait and is not told again."""
    base, cand = pair.steps()
    same_wait = wait_before(pair.base, pair.bi) == wait_before(pair.cand, pair.ci)
    if same_wait or base.view.vt_ms == cand.view.vt_ms:
        return []
    body = (
        f"the {BASELINE} sends this {sent_phrase(pair.base, pair.bi)}, "
        f"the {CANDIDATE} {sent_phrase(pair.cand, pair.ci)}"
    )
    return [Event(pair.row, pair.at, body, "numbered")]


def _same_answer(base: StepFacts, cand: StepFacts) -> str:
    note = answer_note(base, cand)
    return f"get the same answer; {'the messages differ only outside it' if note is None else note.clause}"


def _match_events(pair: _Pair) -> list[Event]:
    base, cand = pair.steps()
    timing, shared = _time_events(pair), pair.shared()
    if base.response_digest == cand.response_digest and base.view.faults == cand.view.faults:
        alike = _fault_events(pair) or [Event(pair.row, pair.at, "", "match")]
        return [*timing, *alike]
    head = f"both send the same request to {_target(base)}"
    fields = json_differences(base, cand)
    if shared and fields:
        body = f"{head}; the responses differ: {fields_clause(fields)}"
    elif base.response == cand.response:
        body = f"{head} and {_same_answer(base, cand)}"
    elif shared:
        body = f"{head} and the recorded responses differ"
    else:
        body = f"{head}; {_answers(base, cand)}"
    return [*timing, Event(pair.row, pair.at, body, "numbered"), *_fault_events(pair)]


def arguments_diff(base: Mapping[str, object], cand: Mapping[str, object]) -> str:
    keys = [*base, *(key for key in cand if key not in base)]
    changed = [key for key in keys if base.get(key, _ABSENT) != cand.get(key, _ABSENT)]
    if not changed:
        return "the arguments are the same and the requests differ elsewhere"
    fields = [FieldDifference(key, *windows(_shown(base, key), _shown(cand, key))) for key in changed]
    return fields_clause(fields, MAX_ARGUMENT_DIFFS)


def _shown(arguments: Mapping[str, object], key: str) -> str:
    return compact(arguments[key]) if key in arguments else ABSENT


def _retry_events(pair: _Pair) -> list[Event]:
    shared = pair.shared()
    sentence = attempt_sentence if shared else tool_sentence
    return [
        Event(pair.row, (pair.bi, None), sentence(BASELINE, pair.base, pair.bi), "side"),
        Event(pair.row, (None, pair.ci), sentence(CANDIDATE, pair.cand, pair.ci), "side"),
        *_fault_events(pair),
    ]


def _tool_pair(pair: _Pair) -> list[Event]:
    if pair.retrying():
        return _retry_events(pair)
    b, c = pair.steps()
    head = f"both call {b.view.title} with different arguments: {arguments_diff(b.arguments, c.arguments)}"
    events = [*_time_events(pair), Event(pair.row, pair.at, head, "numbered")]
    if pair.shared():
        return [*events, *_fault_events(pair)]
    if b.response != c.response or b.view.faults != c.view.faults:
        events.append(Event(pair.row, pair.at, _answers(b, c), "numbered"))
    return events


def _model_pair(pair: _Pair) -> list[Event]:
    b, c = pair.steps()
    note = request_note(b, c)
    aside = "" if note is None else f" ({note.clause})"
    head = f"the model requests differ{aside}"
    if pair.shared():
        # The answer is the fault's, so it is never quoted as something a model said.
        body = f"{head}, and {faults_clause(b)} on both sides"
    elif b.view.faults == c.view.faults and b.response == c.response:
        body = f"{head}, and both models answer {reply(b)}"
    else:
        body = f"{head}; {_answers(b, c)}"
    return [*_time_events(pair), Event(pair.row, pair.at, body, "numbered", aside)]


def _other_pair(pair: _Pair) -> list[Event]:
    b, c = pair.steps()
    head = f"both send {b.view.title} with different content"
    if pair.shared():
        return [
            Event(pair.row, pair.at, head, "numbered"),
            *_fault_events(pair),
        ]
    same = b.response == c.response and b.view.faults == c.view.faults
    tail = f"both get {reply(b)}" if same else _answers(b, c)
    return [Event(pair.row, pair.at, f"{head}; {tail}", "numbered")]


def _pair_events(pair: _Pair) -> list[Event]:
    kind = pair.base.steps[pair.bi].view.kind
    if kind is StepKind.TOOL_CALL:
        return _tool_pair(pair)
    if kind is StepKind.MODEL_CALL:
        return _model_pair(pair)
    return _other_pair(pair)


def _divergent_events(
    rows: Sequence[tuple[int, AlignedRow]], base: Trajectory, cand: Trajectory
) -> list[Event]:
    """The differing steps, with shared calls described together."""
    events: list[Event] = []
    for pair in regroup(rows, base, cand):
        if pair.base is not None and pair.cand is not None:
            events.extend(_pair_events(_Pair(pair.row, base, cand, pair.base, pair.cand)))
        elif pair.base is not None:
            events.append(
                Event(pair.row, (pair.base, None), step_sentence(BASELINE, base, pair.base), "side")
            )
        elif pair.cand is not None:
            events.append(
                Event(pair.row, (None, pair.cand), step_sentence(CANDIDATE, cand, pair.cand), "side")
            )
    return events


def _segments(rows: Sequence[AlignedRow]) -> Iterator[tuple[bool, list[tuple[int, AlignedRow]]]]:
    indexed = list(enumerate(rows))
    for matched, group in groupby(indexed, key=lambda item: item[1].op is AlignOp.MATCH):
        yield matched, list(group)


def _once(events: Sequence[Event]) -> list[Event]:
    """The same explanation is not repeated at the next model requests that differ by it."""
    told, result = "", []
    for event in events:
        repeated = event.aside != "" and event.aside == told
        result.append(replace(event, body=event.body.replace(event.aside, "")) if repeated else event)
        told = event.aside or told
    return result


def _place(events: Sequence[Event], omission: Omission) -> int:
    if omission.before is not None:
        other = 1 - omission.side
        return next(at for at, event in enumerate(events) if event.at[other] == omission.before)
    return max(at for at, event in enumerate(events) if event.at[omission.side] == omission.after) + 1


def _with_omissions(events: Sequence[Event], left_out: Sequence[Omission]) -> list[Event]:
    """Each omission in its place, on the row of the step told next."""
    result = list(events)
    for omission in left_out:
        at = _place(result, omission)
        row = result[min(at, len(result) - 1)].row
        result.insert(at, Event(row, (None, None), omission.text, "plain"))
    return result


def narrate(base: Trajectory, cand: Trajectory, alignment: Alignment) -> tuple[NarrationStep, ...]:
    events: list[Event] = []
    for matched, rows in _segments(alignment.rows):
        if matched:
            for row, aligned in rows:
                assert aligned.base is not None and aligned.cand is not None  # noqa: PT018 - match rows have both
                events.extend(_match_events(_Pair(row, base, cand, aligned.base, aligned.cand)))
        else:
            events.extend(_divergent_events(rows, base, cand))
    return merge(_with_omissions(_once(events), omissions(base, cand, alignment)))
