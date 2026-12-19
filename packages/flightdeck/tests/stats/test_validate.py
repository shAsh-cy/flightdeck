"""The E3 validation command: grid, verdict rule and output shape."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

import msgspec
import pytest

from flightdeck.contracts.config import GateConfig
from flightdeck.contracts.results import StatsValidation
from flightdeck.stats import validate
from flightdeck.stats.montecarlo import StreamCounts

ROOT = Path(__file__).resolve().parents[4]


def test_parameters_equal_the_gate_config_defaults() -> None:
    params, config = validate.GateParams(), GateConfig()
    assert (params.alpha, params.beta, params.min_effect) == (config.alpha, config.beta, config.min_effect)
    assert params.reference_success == config.reference_success
    assert params.budget_trials == config.budget_trials
    assert config.seed == validate.SEED


def test_grid_and_infeasible_cells() -> None:
    cells = validate.grid()
    assert len(cells) == 24
    feasible, skipped = validate.split_feasible(cells)
    assert [(c.p_baseline, c.effect, c.rho) for c, _ in skipped] == [(0.9, 0.3, 0.5)]
    assert len(feasible) == 23


def test_type_one_cell_fails_when_rate_exceeds_alpha_by_more_than_the_half_width() -> None:
    params = validate.GateParams()
    cell = validate.Cell(p_baseline=0.5, effect=0.0, rho=0.0)
    # 0.06 with n = 10,000 has half-width 0.0047: 0.06 > 0.0547 fails.
    bad = validate.summarise(
        params, cell, StreamCounts(streams=10_000, rejections=600, acceptances=9_400, trials=1)
    )
    good = validate.summarise(
        params, cell, StreamCounts(streams=10_000, rejections=540, acceptances=9_460, trials=1)
    )
    assert not bad.ok
    assert good.ok  # 0.054 is within its half-width 0.0044 of 0.05
    assert validate.verdict([good]) == "pass"
    assert validate.verdict([good, bad]) == "fail"


def test_low_power_is_reported_but_never_fails_the_run() -> None:
    params = validate.GateParams()
    cell = validate.Cell(p_baseline=0.5, effect=0.1, rho=0.0)
    weak = validate.summarise(
        params, cell, StreamCounts(streams=1_000, rejections=300, acceptances=0, trials=1)
    )
    assert not weak.ok
    assert weak.nominal == pytest.approx(0.8)
    assert validate.verdict([weak]) == "pass"


def _reverse_order_mapper[T, U](f: Callable[[T], U], items: Iterable[T]) -> Iterator[U]:
    """Run items last to first, as an out-of-order pool might, and return results in order."""
    listed = list(items)
    results = [f(x) for x in reversed(listed)]
    return iter(results[::-1])


def test_results_do_not_depend_on_the_order_chunks_run_in() -> None:
    params = validate.GateParams()
    cells = validate.grid()[:2]
    a = validate.run_cells(params, cells, streams=7_000, seed=3, mapper=map)
    b = validate.run_cells(params, cells, streams=7_000, seed=3, mapper=_reverse_order_mapper)
    assert a == b
    assert a[0].streams == 7_000


def test_main_writes_a_stats_validation_document(tmp_path: Path) -> None:
    out = tmp_path / "sv.json"
    code = validate.main(["--out", str(out), "--streams", "300", "--seed", "5", "--workers", "1"])
    document = msgspec.json.decode(out.read_bytes(), type=StatsValidation, strict=True)
    assert code == (0 if document.verdict == "pass" else 1)
    assert len(document.cells) == 23
    assert set(json.loads(out.read_text())) == set(StatsValidation.__struct_fields__)
    assert document.command.endswith("--streams 300 --seed 5")
    assert all(c.streams == 300 for c in document.cells)


def test_main_rejects_bad_arguments(tmp_path: Path) -> None:
    assert validate.main(["--out", str(tmp_path / "x.json"), "--streams", "0"]) == 64


@pytest.mark.slow
def test_main_with_a_process_pool(tmp_path: Path) -> None:
    out = tmp_path / "sv.json"
    serial = tmp_path / "serial.json"
    validate.main(["--out", str(out), "--streams", "2000", "--workers", "2"])
    validate.main(["--out", str(serial), "--streams", "2000", "--workers", "1"])
    assert json.loads(out.read_text())["cells"] == json.loads(serial.read_text())["cells"]


def test_committed_results_pass_and_match_the_contract() -> None:
    path = ROOT / "results" / "stats-validation.json"
    if not path.exists():
        pytest.skip("results/stats-validation.json not generated yet")
    document = msgspec.json.decode(path.read_bytes(), type=StatsValidation, strict=True)
    assert document.verdict == "pass"
    assert all(cell.streams == 100_000 for cell in document.cells)
