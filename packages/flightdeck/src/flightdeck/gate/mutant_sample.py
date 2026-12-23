"""Checking recorded mutant rows by running a seeded sample of them again.

``make full`` does not run the whole suite. It runs a few changes from scratch and
compares every measured field with the committed row (docs/ADR/0018-mutant-result-reuse.md).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final

from flightdeck.canonical.seeds import uniform
from flightdeck.contracts.results import GateReport, MutantKind, MutantRow
from flightdeck.gate.errors import GateError
from flightdeck.gate.mutants import Change

SAMPLE: Final[Mapping[MutantKind, int]] = {MutantKind.MUTANT: 3, MutantKind.NULL: 1}
"""Changes drawn of each kind."""
MAX_MUTANT_TRIALS: Final = 300
"""A mutant whose committed rows took more candidate trials than this, over the three
strategies, is not drawn. It bounds the sample's cost; a null change always runs its
full fixed-n corpus, so nulls have no bound to meet."""
NOT_MEASURED: Final[frozenset[str]] = frozenset({"miss_decision", "note", "scenario"})
"""Row fields written by hand or by the report, not by a run."""


def draw_sample(changes: Sequence[Change], committed: GateReport, seed: int) -> tuple[Change, ...]:
    """The changes to run again: in the order of a seeded draw per change id, the first of
    each kind that ``committed`` has rows for and that are within the cost bound."""
    cost: dict[str, int] = {}
    for row in committed.rows:
        cost[row.id] = cost.get(row.id, 0) + row.trials
    drawn = sorted(changes, key=lambda change: (uniform("mutant-sample", seed, change.id), change.id))
    sample: list[Change] = []
    for kind, count in SAMPLE.items():
        eligible = [
            c
            for c in drawn
            if c.kind is kind
            and c.id in cost
            and (kind is MutantKind.NULL or cost[c.id] <= MAX_MUTANT_TRIALS)
        ]
        if len(eligible) < count:
            raise GateError(f"a sample needs {count} {kind.value} changes and {len(eligible)} can be drawn")
        sample += eligible[:count]
    return tuple(sample)


def sample_differences(committed: GateReport, measured: GateReport) -> list[str]:
    """Every measured field in which a row of ``measured`` is not the committed row."""
    recorded = {(row.id, row.strategy): row for row in committed.rows}
    differences: list[str] = []
    for row in measured.rows:
        before = recorded.get((row.id, row.strategy))
        if before is None:
            differences.append(f"{row.id} {row.strategy}: no committed row")
        else:
            differences += _row_differences(before, row)
    return differences


def _row_differences(committed: MutantRow, measured: MutantRow) -> list[str]:
    label = f"{measured.id} {measured.strategy}"
    pairs = (
        (name, getattr(committed, name), getattr(measured, name))
        for name in MutantRow.__struct_fields__
        if name not in NOT_MEASURED
    )
    return [
        f"{label}: {name} is {now!r}, committed {before!r}" for name, before, now in pairs if now != before
    ]
