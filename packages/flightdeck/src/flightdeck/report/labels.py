"""The labelling set for E7: trajectories offered to the owner, never with labels.

The build never creates, simulates or pre-fills a label. Trajectories are
chosen by trajectory hash order, which is deterministic and unrelated to
outcome, task or anything a label could correlate with.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Final

from flightdeck.contracts.results import LabelItem, LabelSet
from flightdeck.report.cassettes import read_cassette, read_manifest
from flightdeck.report.views import Trajectory, trajectory

LABEL_LIMIT: Final[int] = 100
LABEL_VALUES: Final[tuple[str, ...]] = ("pass", "fail")


def choose(directories: Iterable[Path], limit: int = LABEL_LIMIT) -> list[Path]:
    """The first ``limit`` distinct trajectories by hash; equal hashes keep the first path."""
    by_hash: dict[str, Path] = {}
    for directory in sorted(directories):
        by_hash.setdefault(read_manifest(directory).trajectory_hash, directory)
    return [by_hash[digest] for digest in sorted(by_hash)[:limit]]


def final_summary(traj: Trajectory) -> str:
    """What the agent said it did, from its last final_status call."""
    final = next((step.final for step in reversed(traj.steps) if step.final is not None), None)
    if final is None:
        return f"no final_status call (status {traj.manifest.outcome.final_status.value})"
    return f"{final.status}: {final.summary}"


def label_set(directories: Iterable[Path], limit: int = LABEL_LIMIT) -> LabelSet:
    items = []
    for directory in choose(directories, limit):
        traj = trajectory(read_cassette(directory))
        view = traj.view(traj.manifest.agent)
        items.append(LabelItem(trajectory=view, final_summary=final_summary(traj)))
    return LabelSet(items=tuple(items), label_values=LABEL_VALUES)
