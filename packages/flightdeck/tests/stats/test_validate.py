"""The E3 validation command: grid, verdict rule and output shape."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

import msgspec
import pytest

from flightdeck.contracts.config import GateConfig
from flightdeck.contracts.results import StatsCell, StatsValidation
from flightdeck.stats import validate
from flightdeck.stats.montecarlo import StreamCounts

ROOT = Path(__file__).resolve().parents[4]


def test_parameters_equal_the_gate_config_defaults() -> None:
    params, config = validate.GateParams(), GateConfig()
    assert (params.alpha, params.beta, params.min_effect) == (config.alpha, config.beta, config.min_effect)
    assert params.budget_trials == config.budget_trials
    assert config.seed == validate.SEED


def test_grid_and_infeasible_cells() -> None:
    cells = validate.grid()
    # 12 (p, delta) pairs times 3 correlations, then the 4 mixtures.
    assert len(cells) == 36 + len(validate.MIXTURES)
    feasible, skipped = validate.split_feasible(cells)
    assert [(c.p_baseline, c.effect, c.rho) for c, _ in skipped] == [
        (0.9, 0.0, -0.3), (0.9, 0.1, -0.3), (0.9, 0.2, -0.3), (0.9, 0.3, -0.3), (0.9, 0.3, 0.5),
    ]  # fmt: skip
    assert len(feasible) == 35


def test_mixtures_average_their_strata() -> None:
    cell = validate.mixture("m", ((0.2, -0.6), (1.0, 1.0)))
    assert (cell.p_baseline, cell.effect, cell.rho) == (0.6, 0.2, 0.0)
    probabilities = cell.probabilities()
    # 0.2 -> 0.8: r = 0.2 * 0.2, i = 0.8 * 0.8; 1.0 -> 0.0: r = 1, i = 0.
    assert probabilities.regression == pytest.approx((0.04 + 1.0) / 2)
    assert probabilities.improvement == pytest.approx(0.64 / 2)
    assert [m.effect for m in (validate.mixture(n, s) for n, s in validate.MIXTURES)] == [0.2, 0.2, 0.2, 0.0]


def _counts(streams: int, rejections: int, acceptances: int) -> StreamCounts:
    return StreamCounts(
        streams=streams,
        rejections=rejections,
        acceptances=acceptances,
        trials=streams,
        pass_trials=acceptances,
    )


def test_type_one_cell_fails_when_rate_exceeds_alpha_by_more_than_the_half_width() -> None:
    params = validate.GateParams()
    cell = validate.Cell(p_baseline=0.5, effect=0.0, rho=0.0)
    # 0.06 with n = 10,000 has half-width 0.0047: 0.06 > 0.0547 fails.
    bad = validate.summarise(params, cell, _counts(10_000, 600, 9_400))
    good = validate.summarise(params, cell, _counts(10_000, 540, 9_460))
    assert not bad.ok
    assert good.ok  # 0.054 is within its half-width 0.0044 of 0.05
    assert validate.verdict([good]) == "pass"
    assert validate.verdict([good, bad]) == "fail"
    assert good.pass_rate.estimate == pytest.approx(0.946)
    assert good.mean_trials_to_pass == pytest.approx(1.0)


def test_effect_cells_fail_when_the_pass_rate_exceeds_beta_by_more_than_the_half_width() -> None:
    params = validate.GateParams()
    for effect in (0.2, 0.3):
        cell = validate.Cell(p_baseline=0.7, effect=effect, rho=0.0)
        # 0.205 at n = 10,000 has half-width 0.0079: within. 0.21 (half-width 0.0080) is not.
        assert validate.summarise(params, cell, _counts(10_000, 7_950, 2_050)).ok
        assert not validate.summarise(params, cell, _counts(10_000, 7_900, 2_100)).ok


def test_low_power_below_the_minimum_effect_is_reported_but_never_fails_the_run() -> None:
    params = validate.GateParams()
    cell = validate.Cell(p_baseline=0.5, effect=0.1, rho=0.0)
    weak = validate.summarise(params, cell, _counts(1_000, 300, 700))
    assert weak.ok
    assert weak.nominal == pytest.approx(0.8)
    assert weak.rejection_rate.estimate == pytest.approx(0.3)


def test_no_pass_means_no_mean_trials_to_pass() -> None:
    cell = validate.Cell(p_baseline=0.5, effect=0.3, rho=0.0)
    assert validate.summarise(validate.GateParams(), cell, _counts(100, 100, 0)).mean_trials_to_pass is None


def _reverse_order_mapper[T, U](f: Callable[[T], U], items: Iterable[T]) -> Iterator[U]:
    """Run items last to first, as an out-of-order pool might, and return results in order."""
    listed = list(items)
    results = [f(x) for x in reversed(listed)]
    return iter(results[::-1])


def test_results_do_not_depend_on_the_order_chunks_run_in() -> None:
    params = validate.GateParams()
    cells = validate.grid()[:1]
    a = validate.run_cells(params, cells, streams=6_000, seed=3, mapper=map)
    b = validate.run_cells(params, cells, streams=6_000, seed=3, mapper=_reverse_order_mapper)
    assert a == b
    assert a[0].streams == 6_000


def test_main_writes_a_stats_validation_document(tmp_path: Path) -> None:
    out = tmp_path / "sv.json"
    code = validate.main(["--out", str(out), "--streams", "300", "--seed", "5", "--workers", "1"])
    document = msgspec.json.decode(out.read_bytes(), type=StatsValidation, strict=True)
    assert code == (0 if document.verdict == "pass" else 1)
    feasible, skipped = validate.split_feasible(validate.grid())
    assert len(document.cells) == len(feasible) == 35
    assert document.skipped == tuple(
        f"p={c.p_baseline} delta={c.effect} rho={c.rho}: {why}" for c, why in skipped
    )
    assert [(c.p_baseline, c.effect, c.rho, c.mixture) for c in document.cells] == [
        (c.p_baseline, c.effect, c.rho, c.mixture) for c in feasible
    ]
    raw = json.loads(out.read_text())
    # The pass floor is written beside the contract's fields; decoding ignores it.
    assert set(raw) == set(StatsValidation.__struct_fields__)
    assert raw["min_pairs_before_pass"] == 48
    assert set(raw["cells"][0]) == set(StatsCell.__struct_fields__)
    assert raw["verdict_rule"] == validate.VERDICT_RULE
    assert document.command.endswith("--streams 300 --seed 5 --min-pairs-before-pass 48")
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
    raw = json.loads(path.read_text())
    assert all("pass_rate" in cell for cell in raw["cells"])
