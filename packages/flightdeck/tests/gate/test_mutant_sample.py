"""Which changes a sample draws, and what counts as a difference."""

from __future__ import annotations

from pathlib import Path

import msgspec
import pytest

from flightdeck.contracts.results import GateReport, MissDecision, MutantKind, MutantRow
from flightdeck.gate.errors import GateError
from flightdeck.gate.mutant_sample import MAX_MUTANT_TRIALS, draw_sample, sample_differences
from flightdeck.gate.mutants import Change, load_changes

REPO = Path(__file__).resolve().parents[4]
SEED = 20261219


@pytest.fixture(scope="module")
def committed() -> GateReport:
    return msgspec.json.decode((REPO / "results" / "mutants.json").read_bytes(), type=GateReport)


@pytest.fixture(scope="module")
def changes() -> tuple[Change, ...]:
    return load_changes(REPO / "mutants" / "mutants.toml")


def test_the_draw_follows_the_seed_and_stays_within_its_cost(
    changes: tuple[Change, ...], committed: GateReport
) -> None:
    samples = [draw_sample(changes, committed, seed) for seed in range(SEED, SEED + 20)]
    assert samples[0] == draw_sample(tuple(reversed(changes)), committed, SEED)
    assert len({frozenset(c.id for c in sample) for sample in samples}) > 5, "the seed decides"
    cost: dict[str, int] = {}
    for row in committed.rows:
        cost[row.id] = cost.get(row.id, 0) + row.trials
    for sample in samples:
        kinds = [c.kind for c in sample]
        assert (kinds.count(MutantKind.MUTANT), kinds.count(MutantKind.NULL)) == (3, 1)
        assert all(cost[c.id] <= MAX_MUTANT_TRIALS for c in sample if c.kind is MutantKind.MUTANT)


def test_too_few_changes_to_draw_is_an_error(changes: tuple[Change, ...], committed: GateReport) -> None:
    mutants = [c for c in changes if c.kind is MutantKind.MUTANT]
    with pytest.raises(GateError, match="1 null changes and 0"):
        draw_sample(mutants, committed, SEED)


def test_measured_fields_are_compared_and_written_ones_are_not(committed: GateReport) -> None:
    row = committed.rows[0]

    def report(changed: MutantRow) -> GateReport:
        return msgspec.structs.replace(committed, rows=(changed,))

    written = msgspec.structs.replace(row, note="n", miss_decision=MissDecision.ACCEPT, scenario="s")
    assert sample_differences(committed, report(written)) == []
    measured = msgspec.structs.replace(row, trials=row.trials + 1, driving_trajectories=("a" * 64,))
    label = f"{row.id} {row.strategy}"
    assert sample_differences(committed, report(measured)) == [
        f"{label}: trials is {row.trials + 1}, committed {row.trials}",
        f"{label}: driving_trajectories is {('a' * 64,)!r}, committed {row.driving_trajectories!r}",
    ]
    other = msgspec.structs.replace(row, id="M99")
    assert sample_differences(committed, report(other)) == [f"M99 {row.strategy}: no committed row"]
