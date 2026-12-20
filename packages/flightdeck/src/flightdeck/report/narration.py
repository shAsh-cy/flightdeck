"""Narration: the aligned trajectories told step by step, from templates (ADR 0011).

Nothing here is written per scenario. Each alignment row becomes events chosen by
the step kind, the faults recorded on it and whether the two sides agree:

- consecutive matching rows with the same responses: "Steps 1 to 4 match: ...";
- a fault both sides met: "Step 5: the fault plan withholds the response ...";
- inside a run of differences, the two sides are aligned again by step kind and
  title, so a call both sides made is described once with what differs, and a
  step only one side made is told as that side's action and what came back;
- consecutive events with the same wording are merged into one, with the range
  of steps and a count, so a storm of identical retries is one sentence.

Steps are numbered from 1 within each trajectory, as the diff view's cards are: "Step 7"
when both sides are at the same position, "Baseline step 7, candidate step 8" when not.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import groupby
from typing import Final

from flightdeck.contracts.results import AlignedRow, AlignOp, FaultMark, NarrationStep, StepKind
from flightdeck.report.alignment import Alignment, align
from flightdeck.report.fault_text import fault_action
from flightdeck.report.steps_text import faults_clause, previous_attempt, reply, step_sentence, tool_sentence
from flightdeck.report.text import compact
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
    """"match", "numbered" ("Step 5: ...") or "side" ("The baseline ...")."""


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


def _render(first: Event, last: Event, count: int) -> str:
    label = step_label(first.at, last.at)
    body = first.body
    if first.style == "side":
        # The label names the side already: "Baseline step 5: retries ...".
        for side in (BASELINE, CANDIDATE):
            body = body.removeprefix(f"The {side} ")
    lower = f"{body[0].lower()}{body[1:]}" if body else ""
    if first.style == "match":
        if count == 1:
            return f"{label} matches: the same request got the same response."
        return f"{label} match: the same requests got the same responses."
    if count > 1:
        return f"{label}, {count} times: {lower}."
    if first.style == "numbered":
        return f"{label}: {first.body}."
    return f"{label}: {lower}."


def merge(events: Sequence[Event]) -> tuple[NarrationStep, ...]:
    """Consecutive events with the same wording become one sentence."""
    steps = []
    for _, group in groupby(events, key=lambda event: (event.style, event.body)):
        members = list(group)
        steps.append(NarrationStep(row=members[0].row, text=_render(members[0], members[-1], len(members))))
    return tuple(steps)


def _target(step: StepFacts) -> str:
    return "the model" if step.view.kind is StepKind.MODEL_CALL else step.view.title


def _side_clause(side: str, step: StepFacts, faults: Sequence[FaultMark]) -> str:
    if faults:
        return f"for the {side} {faults_clause(faults)}"
    return f"the {side} gets {reply(step)}"


def _match_events(row: int, at: At, base: StepFacts, cand: StepFacts) -> list[Event]:
    faults = base.view.faults
    if faults == cand.view.faults and base.response_digest == cand.response_digest:
        if not faults:
            return [Event(row, at, "", "match")]
        return [Event(row, at, f"the fault plan {fault_action(mark)}", "numbered") for mark in faults]
    body = (
        f"both send the same request to {_target(base)}; "
        f"{_side_clause(BASELINE, base, faults)}; {_side_clause(CANDIDATE, cand, cand.view.faults)}"
    )
    return [Event(row, at, body, "numbered")]


def arguments_diff(base: Mapping[str, object], cand: Mapping[str, object]) -> str:
    keys = [*base, *(key for key in cand if key not in base)]
    changed = [key for key in keys if base.get(key, _ABSENT) != cand.get(key, _ABSENT)]
    if not changed:
        return "the arguments are the same and the requests differ elsewhere"
    parts = [
        f"{key} is {_shown(base, key)} in the baseline and {_shown(cand, key)} in the candidate"
        for key in changed[:MAX_ARGUMENT_DIFFS]
    ]
    extra = len(changed) - MAX_ARGUMENT_DIFFS
    return "; ".join(parts) + (f"; and {extra} more" if extra > 0 else "")


def _shown(arguments: Mapping[str, object], key: str) -> str:
    return compact(arguments[key]) if key in arguments else "absent"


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

    def own_faults(self) -> tuple[tuple[FaultMark, ...], tuple[FaultMark, ...], tuple[FaultMark, ...]]:
        """(faults both met, baseline only, candidate only)."""
        b, c = (step.view.faults for step in self.steps())
        shared = tuple(mark for mark in b if mark in c)
        return shared, tuple(m for m in b if m not in shared), tuple(m for m in c if m not in shared)


def _tool_pair(pair: _Pair) -> list[Event]:
    b, c = pair.steps()
    shared, b_own, c_own = pair.own_faults()
    events = [Event(pair.row, pair.at, f"the fault plan {fault_action(mark)}", "numbered") for mark in shared]
    retrying = previous_attempt(pair.base, pair.bi) or previous_attempt(pair.cand, pair.ci)
    if retrying:
        return [
            *events,
            Event(pair.row, (pair.bi, None), tool_sentence(BASELINE, pair.base, pair.bi, b_own), "side"),
            Event(pair.row, (None, pair.ci), tool_sentence(CANDIDATE, pair.cand, pair.ci, c_own), "side"),
        ]
    head = f"both call {b.view.title} with different arguments: {arguments_diff(b.arguments, c.arguments)}"
    events.insert(0, Event(pair.row, pair.at, head, "numbered"))
    if b_own or c_own or (not shared and reply(b) != reply(c)):
        tail = f"{_side_clause(BASELINE, b, b_own)}; {_side_clause(CANDIDATE, c, c_own)}"
        events.append(Event(pair.row, pair.at, tail, "numbered"))
    return events


def _model_pair(pair: _Pair) -> list[Event]:
    b, c = pair.steps()
    shared, b_own, c_own = pair.own_faults()
    if not (b_own or c_own) and reply(b) == reply(c):
        body = f"the model requests differ, and both models answer {reply(b)}"
    else:
        body = (
            "the model requests differ; "
            f"{_model_clause(BASELINE, b, b_own)}; {_model_clause(CANDIDATE, c, c_own)}"
        )
    faults = [Event(pair.row, pair.at, f"the fault plan {fault_action(mark)}", "numbered") for mark in shared]
    return [Event(pair.row, pair.at, body, "numbered"), *faults]


def _model_clause(side: str, step: StepFacts, faults: Sequence[FaultMark]) -> str:
    if faults:
        return f"for the {side} {faults_clause(faults)}"
    return f"the {side}'s model answers {reply(step)}"


def _other_pair(pair: _Pair) -> list[Event]:
    b, c = pair.steps()
    _, b_own, c_own = pair.own_faults()
    body = (
        f"both send {b.view.title} with different content; "
        f"{_side_clause(BASELINE, b, b_own)}; {_side_clause(CANDIDATE, c, c_own)}"
    )
    return [Event(pair.row, pair.at, body, "numbered")]


def _pair_events(pair: _Pair) -> list[Event]:
    kind = pair.base.steps[pair.bi].view.kind
    if kind is StepKind.TOOL_CALL:
        return _tool_pair(pair)
    if kind is StepKind.MODEL_CALL:
        return _model_pair(pair)
    return _other_pair(pair)


def _shape(step: StepFacts) -> str:
    return f"{step.view.kind.value}:{step.view.title}"


def _divergent_events(
    rows: Sequence[tuple[int, AlignedRow]], base: Trajectory, cand: Trajectory
) -> list[Event]:
    """Re-align the differing steps by kind and title to describe shared calls together."""
    b_rows = [(row, aligned.base) for row, aligned in rows if aligned.base is not None]
    c_rows = [(row, aligned.cand) for row, aligned in rows if aligned.cand is not None]
    inner = align([_shape(base.steps[i]) for _, i in b_rows], [_shape(cand.steps[i]) for _, i in c_rows])
    events: list[Event] = []
    for sub in inner.rows:
        if sub.base is not None and sub.cand is not None:
            (row, bi), (_, ci) = b_rows[sub.base], c_rows[sub.cand]
            events.extend(_pair_events(_Pair(row, base, cand, bi, ci)))
        elif sub.base is not None:
            row, bi = b_rows[sub.base]
            events.append(Event(row, (bi, None), step_sentence(BASELINE, base, bi), "side"))
        elif sub.cand is not None:
            row, ci = c_rows[sub.cand]
            events.append(Event(row, (None, ci), step_sentence(CANDIDATE, cand, ci), "side"))
    return events


def _segments(rows: Sequence[AlignedRow]) -> Iterator[tuple[bool, list[tuple[int, AlignedRow]]]]:
    indexed = list(enumerate(rows))
    for matched, group in groupby(indexed, key=lambda item: item[1].op is AlignOp.MATCH):
        yield matched, list(group)


def narrate(base: Trajectory, cand: Trajectory, alignment: Alignment) -> tuple[NarrationStep, ...]:
    events: list[Event] = []
    for matched, rows in _segments(alignment.rows):
        if matched:
            for row, aligned in rows:
                assert aligned.base is not None and aligned.cand is not None  # noqa: PT018 - match rows have both
                events.extend(
                    _match_events(
                        row, (aligned.base, aligned.cand), base.steps[aligned.base], cand.steps[aligned.cand]
                    )
                )
        else:
            events.extend(_divergent_events(rows, base, cand))
    return merge(events)
