"""open-items.json: how far each experiment got, from its results files alone."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import msgspec
import pytest

from flightdeck.contracts.results import (
    ExperimentItem,
    ProgressStatus,
    Strategy,
)
from flightdeck.report.errors import ResultsFileError
from flightdeck.report.evidence import ResultsDir
from flightdeck.report.open_items import PARTS, build_open_items
from flightdeck.runner.plan import EXPERIMENTS

REPO = Path(__file__).resolve().parents[4]
OUTCOME = {"checker_passed": True, "final_status": "done"}


def items(root: Path) -> dict[str, ExperimentItem]:
    return {item.id: item for item in build_open_items(ResultsDir(root)).items}


def full_suite(tier: int) -> dict[str, object]:
    """A suite file with one change under every strategy."""
    committed = json.loads((REPO / "results" / "mutants.json").read_text())
    rows = [row for row in committed["rows"] if row["id"] == "M01"]
    assert len(rows) == len(Strategy)
    return {**committed, "tier": tier, "rows": rows}


def write(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(msgspec.json.encode(value))


def trials(path: Path, count: int, *, verdict: str = "pass", simulated: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as out:
        for trial in range(count):
            key = {"task": "refunds-01", "fault_plan": "clean", "seed": 1, "trial": trial}
            line = {"simulated": simulated, "key": key, "outcome": {"verdict": verdict, **OUTCOME}}
            out.write(json.dumps({"experiment": "E4a", **line}) + "\n")


def test_nothing_is_complete_without_results(tmp_path: Path) -> None:
    report = build_open_items(ResultsDir(tmp_path))
    assert (report.complete, report.total) == (0, 7)
    assert [item.id for item in report.items] == ["E1", "E2", "E3", "E4a", "E4b", "E5", "E6", "E7"]
    assert {item.status for item in report.items} == {ProgressStatus.NOT_RUN}
    assert all(item.source is None and item.command for item in report.items)
    assert not any(re.search(r"\d", item.detail) for item in report.items), "no number without a file"


def test_the_gate_experiment_needs_both_tiers(tmp_path: Path) -> None:
    write(tmp_path / "mutants.json", full_suite(1))
    first = items(tmp_path)["E2"]
    assert (first.status, first.command) == (ProgressStatus.PARTIAL, "make mutants-local")
    assert first.detail == "Tier 1 (simulated model): complete; Tier 2 (local model): not run."
    rows = full_suite(2)["rows"]
    assert isinstance(rows, list)
    write(tmp_path / "mutants-tier2.json", {**full_suite(2), "rows": rows[:1]})
    assert items(tmp_path)["E2"].detail.endswith("Tier 2 (local model): started.")
    write(tmp_path / "mutants-tier2.json", full_suite(2))
    both = items(tmp_path)["E2"]
    assert (both.status, both.source) == (ProgressStatus.COMPLETE, "results/mutants-tier2.json")


def test_reliability_counts_distinct_finished_trials_of_a_real_model(tmp_path: Path) -> None:
    path = tmp_path / "experiments" / "E4a-local.jsonl"
    trials(tmp_path / "experiments" / "E4a-simulated-v1.jsonl", 576, simulated=True)
    trials(path, 10, verdict="errored")
    assert items(tmp_path)["E4a"].status is ProgressStatus.NOT_RUN
    trials(path, 4)
    trials(path, 4)
    part = items(tmp_path)["E4a"]
    assert (part.status, part.detail) == (ProgressStatus.PARTIAL, "4 of 576 trials with one model.")
    trials(path, 576)
    done = build_open_items(ResultsDir(tmp_path))
    assert items(tmp_path)["E4a"].status is ProgressStatus.COMPLETE
    assert done.complete == 0, "E4 also needs E4b"
    path.write_text("{}\n")
    with pytest.raises(ResultsFileError, match=r"E4a-local\.jsonl"):
        build_open_items(ResultsDir(tmp_path))


def test_the_other_experiments_are_complete_once_their_file_exists(tmp_path: Path) -> None:
    for name in ("replay-fidelity.json", "perf.json", "head-to-head.json"):
        shutil.copy(REPO / "results" / name, tmp_path / name)
    write(
        tmp_path / "judge-agreement.json", {"kappa": 0.7, "n": 31, "judge_unparseable": 0, "prompt_id": "p"}
    )
    found = items(tmp_path)
    complete = {name for name, item in found.items() if item.status is ProgressStatus.COMPLETE}
    assert complete == {"E1", "E5", "E6", "E7"}
    assert "31" in found["E7"].detail
    assert build_open_items(ResultsDir(tmp_path)).complete == 4


def test_the_overhead_result_says_how_many_of_its_targets_were_met(tmp_path: Path) -> None:
    report = json.loads((REPO / "results" / "perf.json").read_text())
    targets = [metric for metric in report["metrics"] if metric["met"] is not None]
    for count, metric in enumerate(targets):
        metric["met"] = count == 0
    write(tmp_path / "perf.json", report)
    expected = f"{report['runs']} runs; 1 of {len(targets)} targets met."
    assert items(tmp_path)["E5"].detail == expected


def test_the_committed_results_leave_the_owner_runs_open() -> None:
    found = {item.id: item for item in build_open_items(ResultsDir(REPO / "results")).items}
    assert found["E1"].status is ProgressStatus.COMPLETE
    assert found["E3"].status is ProgressStatus.COMPLETE


def test_titles_commands_and_sizes_are_the_pre_registered_ones() -> None:
    text = (REPO / "docs" / "EXPERIMENTS.md").read_text()
    headings = dict(re.findall(r"^## (E\d[ab]?)\. (.+?)(?: \([^)]*\))?$", text, flags=re.MULTILINE))
    assert {part.id: part.title for part in PARTS} == headings
    for command in ("make mutants-local", "make stats-validate", "make exp-local", "make perf"):
        assert f"`{command}`" in text
    for part in PARTS:
        if part.experiment == "E4":
            plan = EXPERIMENTS[part.id]
            tasks = 24 if plan.first_per_subject is None else 3 * plan.first_per_subject
            assert part.progress.trials == tasks * len(plan.plans) * plan.trials  # type: ignore[attr-defined]
