"""What differs between two aligned steps, found in the full recorded text.

Narration and the diff view's cards show excerpts. Cutting two long texts from the
start can produce the same excerpt twice, which hides the difference, so the
comparison comes first: a JSON payload is described by the fields that differ, and
any other text by a window around the first difference. Two requests that read the same are
told apart by a note (request_notes.py).
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace

import msgspec

from flightdeck.contracts.results import AlignedRow, AlignOp
from flightdeck.report.alignment import Alignment, align
from flightdeck.report.fields import FieldDifference, field_differences
from flightdeck.report.request_notes import Note, answer_note, request_note
from flightdeck.report.text import decode_json, shorten, windows
from flightdeck.report.views import StepFacts, Trajectory


def json_differences(base: StepFacts, cand: StepFacts) -> tuple[FieldDifference, ...]:
    """The differing response fields when both responses are JSON objects, else empty."""
    left, right = decode_json(base.response), decode_json(cand.response)
    if not (isinstance(left, dict) and isinstance(right, dict)):
        return ()
    return field_differences(left, right)


@dataclass(frozen=True, slots=True)
class StepPair:
    """One described line: the alignment row it belongs to and the step on each side."""

    row: int
    base: int | None
    cand: int | None


def _shape(step: StepFacts) -> str:
    return f"{step.view.kind.value}:{step.view.title}"


def regroup(rows: Sequence[tuple[int, AlignedRow]], base: Trajectory, cand: Trajectory) -> Iterator[StepPair]:
    """Aligns a run of differing steps again by kind and title, so that a call both sides
    made is one pair even though its request differs."""
    b_rows = [(row, aligned.base) for row, aligned in rows if aligned.base is not None]
    c_rows = [(row, aligned.cand) for row, aligned in rows if aligned.cand is not None]
    inner = align([_shape(base.steps[i]) for _, i in b_rows], [_shape(cand.steps[i]) for _, i in c_rows])
    for sub in inner.rows:
        left = None if sub.base is None else b_rows[sub.base]
        right = None if sub.cand is None else c_rows[sub.cand]
        first = left or right
        if first is not None:
            yield StepPair(first[0], left and left[1], right and right[1])


def step_pairs(base: Trajectory, cand: Trajectory, alignment: Alignment) -> Iterator[tuple[int, int]]:
    """The steps described together: the matching ones, and those of the same kind and title
    inside a run of differences."""
    run: list[tuple[int, AlignedRow]] = []
    for row, aligned in enumerate((*alignment.rows, None)):
        if aligned is not None and aligned.op is not AlignOp.MATCH:
            run.append((row, aligned))
            continue
        for pair in regroup(run, base, cand):
            if pair.base is not None and pair.cand is not None:
                yield pair.base, pair.cand
        run = []
        if aligned is not None and aligned.base is not None and aligned.cand is not None:
            yield aligned.base, aligned.cand


def _annotate(
    changes: tuple[dict[str, str], dict[str, str]], name: str, text: str, note: Note | None
) -> None:
    """Puts what differs before an excerpt that would otherwise be the same on both cards."""
    if note is not None:
        for side, words in zip(changes, (note.base, note.cand), strict=True):
            side[f"{name}_text"] = shorten(f"{words}; {text}" if text else words)


def _focus(base: StepFacts, cand: StepFacts) -> tuple[StepFacts, StepFacts]:
    changes: tuple[dict[str, str], dict[str, str]] = ({}, {})
    for name in ("request", "response"):
        texts = getattr(base, name), getattr(cand, name)
        if texts[0] != texts[1]:
            for side, text in zip(changes, windows(*texts), strict=True):
                side[f"{name}_text"] = text
    _annotate(changes, "request", base.request, request_note(base, cand))
    _annotate(changes, "response", base.response, answer_note(base, cand))
    left, right = (
        replace(step, view=msgspec.structs.replace(step.view, **side)) if side else step
        for step, side in zip((base, cand), changes, strict=True)
    )
    return left, right


def focused(base: Trajectory, cand: Trajectory, alignment: Alignment) -> tuple[Trajectory, Trajectory]:
    """Both trajectories with the excerpts of paired steps moved to where they differ, for
    texts whose first difference is beyond what an excerpt from the start shows."""
    left, right = list(base.steps), list(cand.steps)
    for bi, ci in step_pairs(base, cand, alignment):
        left[bi], right[ci] = _focus(base.steps[bi], cand.steps[ci])
    return replace(base, steps=tuple(left)), replace(cand, steps=tuple(right))
