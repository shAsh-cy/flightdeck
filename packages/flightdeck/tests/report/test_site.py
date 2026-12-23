"""site/data generation, evidence, README block and the report command."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from pathlib import Path

import msgspec
import pytest

from flightdeck.contracts.cassette import Verdict
from flightdeck.contracts.config import GateConfig
from flightdeck.contracts.results import Decision as GateDecision
from flightdeck.contracts.results import (
    Distribution,
    Evidence,
    GateReport,
    LabelSet,
    MissDecision,
    MutantKind,
    MutantRow,
    OpenItems,
    PerfMetric,
    PerfReport,
    ReliabilityReport,
    RunStatus,
    Scenario,
    ScenarioIndexEntry,
    SiteMeta,
    StatsValidation,
    Strategy,
    StrategySummary,
)
from flightdeck.report.encoding import dumps, round4
from flightdeck.report.errors import MarkerError, ResultsFileError
from flightdeck.report.evidence import ResultsDir, build_evidence
from flightdeck.report.labels import LABEL_VALUES, choose, label_set
from flightdeck.report.markers import replace_between
from flightdeck.report.readme import BEGIN, END, render_results_block, update_readme
from flightdeck.report.reliability import StatsFns, TrialRow, build_reliability
from flightdeck.report.scenarios import CURATED, build_scenario
from flightdeck.report.site import SiteInputs, write_site_data

FILE_TYPES = {
    "meta.json": SiteMeta,
    "evidence.json": Evidence,
    "reliability.json": ReliabilityReport,
    "gate.json": GateReport,
    "labels.json": LabelSet,
    "stats.json": StatsValidation,
    "perf.json": PerfReport,
    "open-items.json": OpenItems,
    "scenarios/index.json": tuple[ScenarioIndexEntry, ...],
}


@dataclass(frozen=True)
class Iv:
    estimate: float
    lo: float
    hi: float


def fake_stats() -> StatsFns:
    return StatsFns(
        pass_hat_k=lambda counts, k: Iv(0.123456789, 0.1, 0.2),
        pass_at_k=lambda counts, k: Iv(0.9, 0.8, 1.0),
        retention=lambda f, c, label: Iv(0.5, 0.4, 0.6),
    )


def gate_report() -> GateReport:
    summary = StrategySummary(
        strategy=Strategy.SEQUENTIAL_IMPACT,
        mutants_detected=14,
        mutants_total=15,
        false_alarms=0,
        nulls_total=5,
        inconclusive=1,
        trials=300,
        tokens=90000,
        median_tokens_per_decision=1234.5678,
        masked_changes=0,
    )
    fixed = msgspec.structs.replace(
        summary, strategy=Strategy.FIXED_N, mutants_detected=15, median_tokens_per_decision=9999.4
    )
    row = MutantRow(
        id="M01",
        kind=MutantKind.MUTANT,
        subject="refunds",
        description="d",
        expected_failure="e",
        prediction="p",
        tier=1,
        strategy=Strategy.SEQUENTIAL_IMPACT,
        decision=GateDecision.REGRESSION,
        trials=12,
        tokens=100,
        tasks_replayed_clean=3,
        masked=False,
        detected=True,
        prediction_held=True,
        miss_decision=MissDecision.NONE,
        note="",
    )
    return GateReport(
        tier=1,
        simulated=True,
        alpha=0.05,
        beta=0.2,
        min_effect=0.2,
        budget_trials=400,
        strategies=(fixed, summary),
        rows=(row,),
        command="make mutants",
    )


def perf_report(with_overhead: bool = True) -> PerfReport:
    metrics = [
        PerfMetric(
            id="tool_floor_p50",
            label="floor",
            value=Distribution(median=2100.0, minimum=2000.0, maximum=2300.0, unit="us"),
            target="none (floor)",
            met=None,
        )
    ]
    if with_overhead:
        metrics.append(
            PerfMetric(
                id="tool_overhead_p50",
                label="overhead",
                value=Distribution(median=420.0, minimum=400.0, maximum=500.0, unit="us"),
                target="at most 1 ms",
                met=True,
            )
        )
    return PerfReport(
        machine="cpu, 8 logical CPUs",
        commit="abc",
        runs=5,
        metrics=tuple(metrics),
        stage_breakdown_us={"framing": 1.0},
        command="make perf",
    )


def write_results(directory: Path, *, overhead: bool = True) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "mutants.json").write_bytes(msgspec.json.encode(gate_report()))
    (directory / "perf.json").write_bytes(msgspec.json.encode(perf_report(overhead)))
    (directory / "replay-fidelity.json").write_text(
        '{"replayed": 744, "matched": 744, "mismatches": [], "model_tokens": 0, '
        '"tool_side_effects": 0, "simulated": true, "command": "flightdeck replay", '
        '"extra": 1}'
    )


def _scenario(fx) -> Scenario:
    steps = [fx.tool("lookup_order", {"order_id": "A-1"}, {"v": 1}), fx.final("x")]
    base = fx.write(steps, corpus="base")
    cand = fx.write(
        [steps[0], fx.final("y", "failed")],
        corpus="cand",
        result=fx.outcome(Verdict.FAIL, final_status="failed"),
    )
    return build_scenario("demo", "Demo", "Q?", "M02", base, cand, "flightdeck diff a b")


def _inputs(fx, results: Path) -> SiteInputs:
    rows = [
        TrialRow(
            task="t", fault_plan="clean", verdict=Verdict.PASS, model="m", provider="local", simulated=False
        )
    ]
    labels = [fx.write([fx.final(f"c{i}")], corpus="sim", task=f"refunds-{i:02d}") for i in range(3)]
    return SiteInputs(
        data_commit="abc1234",
        results=ResultsDir(results),
        reliability=build_reliability(rows, fake_stats()),
        scenarios=(_scenario(fx),),
        label_corpus=labels,
    )


def _snapshot(directory: Path) -> dict[str, bytes]:
    return {p.relative_to(directory).as_posix(): p.read_bytes() for p in sorted(directory.rglob("*.json"))}


def test_regeneration_is_byte_identical_and_decodes_into_contract_types(fx, tmp_path) -> None:
    results = tmp_path / "results"
    write_results(results)
    inputs = _inputs(fx, results)
    first, second = tmp_path / "one", tmp_path / "two"
    written = write_site_data(first, inputs)
    write_site_data(second, inputs)
    assert _snapshot(first) == _snapshot(second)
    write_site_data(first, inputs)
    assert _snapshot(first) == _snapshot(second)
    assert {p.relative_to(first).as_posix() for p in written} == {*FILE_TYPES, "scenarios/demo.json"}
    for name, kind in FILE_TYPES.items():
        text = (first / name).read_text(encoding="utf-8")
        assert text.endswith("}\n") or text.endswith("]\n")
        msgspec.json.decode(text, type=kind)
    scenario = msgspec.json.decode((first / "scenarios/demo.json").read_bytes(), type=Scenario)
    assert scenario.id == "demo"
    meta = msgspec.json.decode((first / "meta.json").read_bytes(), type=SiteMeta)
    assert meta.data_commit == "abc1234"
    reliability = (first / "reliability.json").read_text()
    assert "0.1235" in reliability
    assert "0.123456789" not in reliability


def test_missing_results_give_not_run_files_and_no_numbers(fx, tmp_path) -> None:
    inputs = _inputs(fx, tmp_path / "absent")
    out = tmp_path / "site"
    write_site_data(out, inputs)
    evidence = msgspec.json.decode((out / "evidence.json").read_bytes(), type=Evidence)
    assert [item.status for item in evidence.items] == [RunStatus.NOT_RUN] * 4
    assert [item.command for item in evidence.items] == [
        "flightdeck replay --corpus sim --all --json",
        "make mutants",
        "make mutants",
        "make perf",
    ]
    assert all(item.value == "not run" for item in evidence.items)
    gate = msgspec.json.decode((out / "gate.json").read_bytes(), type=GateReport)
    assert (gate.rows, gate.strategies, gate.command, gate.alpha) == (
        (),
        (),
        "make mutants",
        GateConfig().alpha,
    )
    stats = msgspec.json.decode((out / "stats.json").read_bytes(), type=StatsValidation)
    assert (stats.cells, stats.verdict, stats.command) == ((), "not run", "make stats-validate")
    perf = msgspec.json.decode((out / "perf.json").read_bytes(), type=PerfReport)
    assert (perf.metrics, perf.runs, perf.command) == ((), 0, "make perf")


def test_stale_scenario_files_are_removed(fx, tmp_path) -> None:
    inputs = _inputs(fx, tmp_path / "absent")
    out = tmp_path / "site"
    (out / "scenarios").mkdir(parents=True)
    (out / "scenarios" / "old.json").write_text("{}")
    write_site_data(out, inputs)
    assert sorted(p.name for p in (out / "scenarios").iterdir()) == ["demo.json", "index.json"]


def test_evidence_from_results(tmp_path) -> None:
    write_results(tmp_path)
    items = build_evidence(ResultsDir(tmp_path)).items
    assert [i.id for i in items] == [
        "replay-fidelity",
        "mutants-detected",
        "tokens-per-decision",
        "proxy-overhead",
    ]
    assert items[0].value == "744 of 744"
    assert items[0].source == "results/replay-fidelity.json"
    assert items[1].value == "14 of 15 (sequential-impact), 0 of 5 null changes flagged"
    assert items[1].detail.startswith("sequential-impact strategy, tier 1. fixed-n: 15 of 15 mutants")
    assert items[2].value == "fixed-n 9,999, sequential-impact 1,235"
    assert "estimated tokens of the simulated model" in items[2].detail
    assert items[3].value == "tool channel 0.420 ms, target met"
    assert items[3].detail == (
        "tool channel: median of 5 runs (min 0.400 ms, max 0.500 ms) on cpu, 8 logical CPUs; "
        "target at most 1 ms: met"
    )
    assert all(i.status is RunStatus.MEASURED for i in items)


def test_evidence_without_overhead_metric_is_not_run(tmp_path) -> None:
    write_results(tmp_path, overhead=False)
    assert build_evidence(ResultsDir(tmp_path)).items[3].status is RunStatus.NOT_RUN


def test_gate_report_without_strategies_is_not_run(tmp_path) -> None:
    report = msgspec.structs.replace(gate_report(), strategies=())
    (tmp_path / "mutants.json").write_bytes(msgspec.json.encode(report))
    items = build_evidence(ResultsDir(tmp_path)).items
    assert items[1].status is RunStatus.NOT_RUN
    assert items[2].status is RunStatus.NOT_RUN


def test_headline_falls_back_to_the_first_strategy(tmp_path) -> None:
    report = gate_report()
    report = msgspec.structs.replace(report, strategies=report.strategies[:1])
    (tmp_path / "mutants.json").write_bytes(msgspec.json.encode(report))
    assert (
        build_evidence(ResultsDir(tmp_path)).items[1].value
        == "15 of 15 (fixed-n), 0 of 5 null changes flagged"
    )


@pytest.mark.parametrize("content", ["{broken", '{"replayed": "many", "matched": 1, "simulated": true}'])
def test_malformed_results_file_is_an_error(tmp_path, content) -> None:
    (tmp_path / "replay-fidelity.json").write_text(content)
    with pytest.raises(ResultsFileError):
        build_evidence(ResultsDir(tmp_path))


def test_labels_are_chosen_by_hash_and_carry_no_labels(fx) -> None:
    dirs = [
        fx.write([fx.final(f"c{i}", summary=f"s{i}")], corpus="sim", task=f"refunds-{i:02d}")
        for i in range(5)
    ]
    duplicate = fx.write([fx.final("c0", summary="s0")], corpus="other", task="refunds-00")
    chosen = choose([*dirs, duplicate], limit=3)
    assert len(chosen) == 3
    hashes = [msgspec.json.decode((d / "manifest.json").read_bytes())["trajectory_hash"] for d in chosen]
    assert hashes == sorted(hashes)
    labels = label_set([*reversed(dirs), duplicate], limit=10)
    assert len(labels.items) == 5
    assert labels.label_values == LABEL_VALUES
    assert labels == label_set(dirs, limit=10)
    item = labels.items[0]
    assert item.trajectory.label == "loop@abc"
    assert item.final_summary.startswith("done: s")
    assert "label" not in msgspec.json.decode(dumps(labels))["items"][0]


def test_label_summary_without_final_status(fx) -> None:
    directory = fx.write([fx.tool("t", {}, {})])
    assert label_set([directory]).items[0].final_summary == "no final_status call (status done)"


def test_encoding_rounds_and_normalises_negative_zero() -> None:
    assert round4(-0.00001) == 0.0
    assert str(round4(-0.00001)) == "0.0"
    assert (
        dumps({"b": 1.23456, "a": [True, -0.0]})
        == '{\n  "a": [\n    true,\n    0.0\n  ],\n  "b": 1.2346\n}\n'
    )


def test_results_block_and_readme_markers(tmp_path) -> None:
    write_results(tmp_path / "results")
    evidence = build_evidence(ResultsDir(tmp_path / "results"))
    rows = [
        TrialRow(
            task="t",
            fault_plan="mixed-30",
            verdict=Verdict.PASS,
            model="sim|v1",
            provider="simulated",
            simulated=True,
        )
    ]
    block = render_results_block(evidence, build_reliability(rows, fake_stats()), "abc1234")
    assert "| Replay fidelity | 744 of 744 (simulated model) |" in block
    assert "| sim\\|v1 (simulated) | 30% | 0.12 [0.10, 0.20], 1 tasks | not enough trials | 0 |" in block
    assert "- E4a: not run. Command: `make exp-local`." in block
    assert "Command: `flightdeck record --corpus sim --all`; read from `cassettes/sim` and" in block
    assert "run store" not in block
    assert "simulated model, not a measurement of any LLM" in block
    assert block.endswith("Data from commit abc1234. Regenerate with `flightdeck report --readme`.\n")
    readme = tmp_path / "README.md"
    readme.write_text(f"# Title\n\nintro\n\n{BEGIN}\nold\n{END}\n\ntail\n")
    assert update_readme(readme, block) is True
    once = readme.read_text()
    assert update_readme(readme, block) is False
    assert readme.read_text() == once
    assert once.startswith(f"# Title\n\nintro\n\n{BEGIN}\n| Claim |")
    assert once.endswith(f"`flightdeck report --readme`.\n{END}\n\ntail\n")


def test_results_block_without_measurements() -> None:
    block = render_results_block(
        Evidence(items=()), ReliabilityReport(series=(), heatmap=(), safety=(), not_run=()), "c"
    )
    assert "simulated" not in block
    assert "Reliability" not in block


def test_marker_errors(tmp_path) -> None:
    with pytest.raises(MarkerError):
        replace_between("no markers", BEGIN, END, "x")
    with pytest.raises(MarkerError):
        replace_between(f"{END}\n{BEGIN}\n", BEGIN, END, "x")
    with pytest.raises(MarkerError):
        update_readme(tmp_path / "missing.md", "x")
    assert replace_between(f"{BEGIN}\nold\n{END}", BEGIN, END, "") == f"{BEGIN}\n{END}"


def test_curated_ids_are_valid_file_names() -> None:
    assert all(spec.id.replace("-", "").isalnum() for spec in CURATED)


def test_a_gate_row_without_a_curated_scenario_opens_its_own(fx, tmp_path) -> None:
    from flightdeck.report.site import gate_report as site_gate_report

    results = tmp_path / "results"
    write_results(results)
    inputs = _inputs(fx, results)
    own = msgspec.structs.replace(inputs.scenarios[0], id="change-m01", mutant="M01")
    rows = site_gate_report(dataclasses.replace(inputs, scenarios=(own,))).rows
    assert [row.scenario for row in rows] == ["change-m01"]
    assert [row.scenario for row in site_gate_report(inputs).rows] == [None]


def test_overhead_evidence_states_both_channels_and_a_missed_target(tmp_path) -> None:
    write_results(tmp_path)
    report = perf_report()
    model = PerfMetric(
        id="model_overhead_p50",
        label="model overhead",
        value=Distribution(median=3357.0, minimum=2600.0, maximum=4100.0, unit="us"),
        target="at most 1 ms",
        met=False,
    )
    report = msgspec.structs.replace(report, metrics=(*report.metrics, model))
    (tmp_path / "perf.json").write_bytes(msgspec.json.encode(report))
    item = build_evidence(ResultsDir(tmp_path)).items[3]
    assert item.value == "tool channel 0.420 ms, target met; model channel 3.357 ms, target missed"


def test_readme_intervals_are_rounded_outward() -> None:
    from flightdeck.report.readme import _down, _up

    assert (_down(0.1667), _up(0.125), _up(0.5417)) == (0.16, 0.13, 0.55)
    assert (_down(0.17), _up(0.17), _up(1.0), _down(0.0)) == (0.17, 0.17, 1.0, 0.0)
