"""Owner labels exported from the UI: validation, normalisation and agreement inputs.

The build never creates, simulates or pre-fills labels (docs/EXPERIMENTS.md E7). Owner
labels are a JSON list; the judge's labels are a judge file, a JSON object written by
``flightdeck judge`` (flightdeck.report.judge). Each reader refuses the other's file.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated, Final

import msgspec

from flightdeck.contracts.errors import ConfigError, InputLimitError
from flightdeck.contracts.results import LABEL_VALUES
from flightdeck.report.judge import JudgeStatus, is_judge_file, read_judge_file

MAX_LABEL_FILE_BYTES: Final = 5 * 1024 * 1024
MIN_OWNER_LABELS: Final = 30
_TRAJECTORY_ID: Final = re.compile(r"^[0-9a-f]{64}$")

Text = Annotated[str, msgspec.Meta(max_length=4000)]


class Label(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    trajectory_id: str
    label: Annotated[str, msgspec.Meta(min_length=1, max_length=64)]
    note: Text = ""


def read_labels(path: Path) -> list[Label]:
    """Parse and validate a labels file: a JSON list of {trajectory_id, label, note}."""
    if not path.is_file():
        raise ConfigError(f"no labels file at {path}")
    if path.stat().st_size > MAX_LABEL_FILE_BYTES:
        raise InputLimitError(f"{path} is larger than {MAX_LABEL_FILE_BYTES} bytes")
    raw = path.read_bytes()
    if is_judge_file(raw):
        raise ConfigError(
            f"{path} is a judge file written by flightdeck judge, not owner labels; pass it with --judge"
        )
    try:
        labels = msgspec.json.decode(raw, type=list[Label])
    except msgspec.MsgspecError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    for label in labels:
        if not _TRAJECTORY_ID.match(label.trajectory_id.strip().lower()):
            raise ConfigError(f"{path}: {label.trajectory_id[:80]!r} is not a trajectory hash")
    return labels


def normalise(labels: list[Label]) -> list[Label]:
    """Trim and lower-case, check against LABEL_VALUES, one label per trajectory, sorted by trajectory id. Two
    different labels for one trajectory are an error rather than a silent choice."""
    chosen: dict[str, Label] = {}
    for raw in labels:
        label = Label(
            trajectory_id=raw.trajectory_id.strip().lower(),
            label=raw.label.strip().lower(),
            note=raw.note.strip(),
        )
        if label.label not in LABEL_VALUES:
            allowed = ", ".join(LABEL_VALUES)
            raise ConfigError(f"label {label.label[:64]!r} for {label.trajectory_id} is not one of {allowed}")
        earlier = chosen.get(label.trajectory_id)
        if earlier is not None and earlier.label != label.label:
            raise ConfigError(
                f"conflicting labels for {label.trajectory_id}: {earlier.label!r}, {label.label!r}"
            )
        chosen[label.trajectory_id] = label
    return [chosen[key] for key in sorted(chosen)]


class JudgeLabels(msgspec.Struct, frozen=True, kw_only=True):
    """The judge's answers from a judge file, as labels plus what could not be used."""

    labels: list[Label]
    unparseable: frozenset[str]
    """Trajectories the judge answered with something other than a label value."""
    prompt_id: str


def read_judge_labels(path: Path) -> JudgeLabels:
    """Labels from a judge file. Entries without a label (unparseable, error) are left out."""
    judged = read_judge_file(path)
    if judged.settings.label_values != LABEL_VALUES:
        raise ConfigError(f"{path} was written for labels {judged.settings.label_values}, not {LABEL_VALUES}")
    labels = [
        Label(trajectory_id=entry.trajectory_id, label=entry.label)
        for entry in judged.entries
        if entry.status is JudgeStatus.LABELLED and entry.label is not None
    ]
    unparseable = frozenset(e.trajectory_id for e in judged.entries if e.status is JudgeStatus.UNPARSEABLE)
    return JudgeLabels(labels=labels, unparseable=unparseable, prompt_id=judged.settings.prompt_id)


def paired(owner: list[Label], judge: list[Label]) -> tuple[list[str], list[str]]:
    """Owner and judge labels for the trajectories both labelled, in trajectory order."""
    judged = {label.trajectory_id: label.label for label in judge}
    pairs = [(label.label, judged[label.trajectory_id]) for label in owner if label.trajectory_id in judged]
    return [a for a, _ in pairs], [b for _, b in pairs]


__all__ = [
    "MIN_OWNER_LABELS",
    "JudgeLabels",
    "Label",
    "normalise",
    "paired",
    "read_judge_labels",
    "read_labels",
]
