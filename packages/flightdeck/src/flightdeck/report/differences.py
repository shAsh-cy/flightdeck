"""What differs between two aligned steps, found in the full recorded text.

Narration and the diff view's cards show excerpts. Cutting two long texts from the
start can produce the same excerpt twice, which hides the difference, so the
comparison comes first: a JSON payload is described by the fields that differ, and
any other text by a window around the first difference.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Final

import msgspec

from flightdeck.contracts.results import AlignedRow, AlignOp
from flightdeck.report.alignment import Alignment, align
from flightdeck.report.text import as_mapping, compact, decode_json, windows
from flightdeck.report.views import StepFacts, Trajectory

MAX_FIELDS: Final[int] = 2
VALUE_LIMIT: Final[int] = 60
ABSENT: Final[str] = "absent"
_MISSING: Final = object()


@dataclass(frozen=True, slots=True)
class FieldDifference:
    path: str
    """For example "items[3].price_minor"."""
    base: str
    cand: str


def _leaf(path: str, base: object, cand: object) -> FieldDifference:
    texts = [ABSENT if value is _MISSING else compact(value) for value in (base, cand)]
    left, right = windows(texts[0], texts[1], VALUE_LIMIT)
    return FieldDifference(path, left, right)


def _mapping_differences(
    path: str, base: Mapping[str, object], cand: Mapping[str, object]
) -> Iterator[FieldDifference]:
    prefix = f"{path}." if path else ""
    for key in (*base, *(key for key in cand if key not in base)):
        yield from _walk(f"{prefix}{key}", base.get(key, _MISSING), cand.get(key, _MISSING))


def _records(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(item, dict) for item in value)


def _walk(path: str, base: object, cand: object) -> Iterator[FieldDifference]:
    if base == cand and type(base) is type(cand):
        return
    if isinstance(base, dict) and isinstance(cand, dict):
        yield from _mapping_differences(path, base, cand)
    elif isinstance(base, list) and isinstance(cand, list) and _records(base) and _records(cand):
        for index in range(max(len(base), len(cand))):
            left = base[index] if index < len(base) else _MISSING
            right = cand[index] if index < len(cand) else _MISSING
            yield from _walk(f"{path}[{index}]", left, right)
    else:
        yield _leaf(path, base, cand)


def field_differences(base: object, cand: object) -> tuple[FieldDifference, ...]:
    """The fields in which two JSON objects differ, in recorded order. Lists of objects are
    compared item by item; any other value is compared whole."""
    return tuple(_mapping_differences("", as_mapping(base), as_mapping(cand)))


def fields_clause(fields: Sequence[FieldDifference], limit: int = MAX_FIELDS) -> str:
    parts = [
        f"{field.path} is {field.base} in the baseline and {field.cand} in the candidate"
        for field in fields[:limit]
    ]
    extra = len(fields) - limit
    return "; ".join(parts) + (f"; and {extra} more" if extra > 0 else "")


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


def _pairs(base: Trajectory, cand: Trajectory, alignment: Alignment) -> Iterator[tuple[int, int]]:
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


def _focus(base: StepFacts, cand: StepFacts) -> tuple[StepFacts, StepFacts]:
    changes: tuple[dict[str, str], dict[str, str]] = ({}, {})
    for name in ("request", "response"):
        texts = getattr(base, name), getattr(cand, name)
        if texts[0] != texts[1]:
            for side, text in zip(changes, windows(*texts), strict=True):
                side[f"{name}_text"] = text
    left, right = (
        replace(step, view=msgspec.structs.replace(step.view, **side)) if side else step
        for step, side in zip((base, cand), changes, strict=True)
    )
    return left, right


def focused(base: Trajectory, cand: Trajectory, alignment: Alignment) -> tuple[Trajectory, Trajectory]:
    """Both trajectories with the excerpts of paired steps moved to where they differ, for
    texts whose first difference is beyond what an excerpt from the start shows."""
    left, right = list(base.steps), list(cand.steps)
    for bi, ci in _pairs(base, cand, alignment):
        left[bi], right[ci] = _focus(base.steps[bi], cand.steps[ci])
    return replace(base, steps=tuple(left)), replace(cand, steps=tuple(right))
