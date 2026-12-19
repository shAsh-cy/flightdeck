"""Results and cassette shapes round-trip through JSON and match the exported schemas."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import msgspec

from flightdeck.contracts.cassette import (
    FORMAT_VERSION,
    GENESIS_HASH,
    Body,
    FinalStatusValue,
    Manifest,
    Message,
    StepRecord,
    TrialOutcome,
    Verdict,
)
from flightdeck.contracts.errors import ReplayDivergenceError
from flightdeck.contracts.ports import CassetteRef
from flightdeck.contracts.results import (
    AlignedRow,
    AlignOp,
    Decision,
    GateResult,
    SafetyCheck,
    Scenario,
    StepKind,
    StepStatus,
    StepView,
    Strategy,
    TrajectoryView,
)
from flightdeck_core.types import Channel, Era, FrameKind

ROOT = Path(__file__).resolve().parents[4]


def _outcome() -> TrialOutcome:
    return TrialOutcome(verdict=Verdict.PASS, checker_passed=True, final_status=FinalStatusValue.DONE)


def _view(label: str) -> TrajectoryView:
    step = StepView(
        index=0,
        channel="tool",
        kind=StepKind.TOOL_CALL,
        key="abc",
        title="lookup_order",
        request_text="order A-1",
        response_text="ok",
        status=StepStatus.OK,
    )
    return TrajectoryView(
        id="h",
        label=label,
        subject="refunds",
        task="refunds-01",
        agent="loop",
        model="sim",
        simulated=True,
        fault_plan="clean",
        seed=1,
        trial=0,
        outcome=_outcome(),
        steps=(step,),
        tokens=0,
    )


def test_scenario_round_trips() -> None:
    scenario = Scenario(
        id="s1",
        title="t",
        question="q",
        mutant="M01",
        baseline=_view("baseline"),
        candidate=_view("candidate"),
        alignment=(AlignedRow(op=AlignOp.MATCH, base=0, cand=0),),
        first_divergence=None,
        conclusion="c",
        narration=(),
        simulated=True,
        command="cmd",
    )
    assert msgspec.json.decode(msgspec.json.encode(scenario), type=Scenario) == scenario


def test_gate_result_round_trips() -> None:
    safety = SafetyCheck(
        baseline_duplicate_side_effects=0,
        candidate_duplicate_side_effects=1,
        baseline_false_confirmations=0,
        candidate_false_confirmations=0,
        regressed=True,
    )
    result = GateResult(
        strategy=Strategy.SEQUENTIAL,
        decision=Decision.REGRESSION,
        alpha=0.05,
        beta=0.2,
        min_effect=0.2,
        budget_trials=400,
        trials=12,
        tokens=0,
        baseline_tokens=0,
        tasks_total=24,
        tasks_replayed_clean=0,
        tasks_live=24,
        sprt=None,
        safety=safety,
        driving_trajectories=("h",),
    )
    assert msgspec.json.decode(msgspec.json.encode(result), type=GateResult) == result


def test_step_record_and_manifest_round_trip() -> None:
    message = Message(kind=FrameKind.REQUEST, body=Body(size=2, text="{}"), method="tools/list")
    record = StepRecord(
        step=0,
        channel=Channel.TOOL,
        era=Era.MCP_2026_07_28,
        key="k",
        occurrence=0,
        vt_ms=0,
        request=message,
        prev=GENESIS_HASH,
        hash="h",
    )
    assert msgspec.json.decode(msgspec.json.encode(record), type=StepRecord) == record
    manifest = Manifest(
        format_version=FORMAT_VERSION,
        recorder_version="0.1.0",
        normalisation_rules="norm-v1",
        redaction_rules="redact-v1",
        corpus="sim",
        subject="refunds",
        task="refunds-01",
        agent="loop@x",
        seed=1,
        trial=0,
        fault_plan="clean",
        fault_plan_hash="p",
        model="sim",
        provider="simulated",
        era=Era.MCP_2025_11_25,
        simulated=True,
        steps=1,
        trajectory_hash="h",
        final_state_digest="d",
        outcome=_outcome(),
    )
    assert msgspec.json.decode(msgspec.json.encode(manifest), type=Manifest) == manifest


def test_cassette_ref_path() -> None:
    ref = CassetteRef(corpus="sim", subject="refunds", task="refunds-01", fault_plan="clean", seed=7, trial=2)
    assert ref.path() == "refunds/refunds-01/clean/s7-t2"


def test_replay_divergence_carries_its_diff() -> None:
    error = ReplayDivergenceError(4, {"expected": "a", "actual": "b"})
    assert error.step_index == 4
    assert error.diff["actual"] == "b"
    assert "step 4" in str(error)


def test_exported_schemas_are_fresh() -> None:
    spec = importlib.util.spec_from_file_location("export_schemas", ROOT / "scripts" / "export_schemas.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["export_schemas"] = module
    spec.loader.exec_module(module)
    for name, text in module.exports().items():
        assert (ROOT / "schemas" / name).read_text(encoding="utf-8") == text, name
