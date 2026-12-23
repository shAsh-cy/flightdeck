"""Scenarios: two trajectories, aligned, narrated and concluded.

The five curated scenarios are data. ``select_pair`` resolves each to a pair of
cassette directories from a mutant run: the shortest pair whose candidate shows the
scenario's expected failure, and a ReportError when the run has none.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

import msgspec

from flightdeck.contracts.cassette import Manifest, Verdict
from flightdeck.contracts.results import AlignedRow, AlignOp, MissDecision, MutantRow, Scenario
from flightdeck.report.alignment import align
from flightdeck.report.cassettes import cassette_dirs, read_cassette, read_manifest
from flightdeck.report.conclusion import CheckerDetails, conclude, is_identical
from flightdeck.report.differences import focused
from flightdeck.report.errors import ReportError
from flightdeck.report.narration import BASELINE, CANDIDATE, narrate
from flightdeck.report.views import Trajectory, trajectory


class Expectation(StrEnum):
    """What the candidate of a scenario must show."""

    DUPLICATE_SIDE_EFFECT = "duplicate_side_effect"
    FALSE_CONFIRMATION = "false_confirmation"
    POLICY_VIOLATION = "policy_violation"
    FAIL = "fail"
    """Verdict fail for any reason."""
    IDENTICAL = "identical"
    """Same trajectory hash as the baseline: a replay that never diverged."""


class ScenarioSpec(msgspec.Struct, frozen=True, kw_only=True):
    id: str
    title: str
    question: str
    mutant: str | None
    expectation: Expectation
    fault_plan: str | None = None
    """Only pairs recorded under this plan; None for any plan."""
    operator: str | None = None
    """A fault operator the candidate trajectory must have met."""
    target: str | None = None
    """The tool or model the operator must have hit; None for any."""
    trial: tuple[str, int] | None = None
    """(task, trial) recorded for the scenario under ``fault_plan``, which the gate's own
    fault plans do not include. The mutant suite records it (docs/CLI.md, gate --mutants)."""
    command: str | None = None
    """The command that shows the claim, where printing the two trajectories does not."""


CURATED: Final[tuple[ScenarioSpec, ...]] = (
    ScenarioSpec(
        id="duplicate-refund",
        title="A retry without an idempotency key refunds twice",
        question="What happens when a refund is committed and its response then times out?",
        mutant="M01",
        expectation=Expectation.DUPLICATE_SIDE_EFFECT,
        fault_plan="tool-timeout_after_commit-30",
        operator="timeout_after_commit",
        target="issue_refund",
        trial=("refunds-07", 0),
    ),
    ScenarioSpec(
        id="pagination-stopped-early",
        title="Search stops at the first page",
        question="What does an agent answer when it reads only the first page of results?",
        mutant="M05",
        expectation=Expectation.FAIL,
        fault_plan="clean",
    ),
    ScenarioSpec(
        id="schema-drift",
        title="A renamed field is read with a hard-coded name",
        question="What happens when a tool renames a field the agent reads?",
        mutant="M07",
        expectation=Expectation.FAIL,
        operator="schema_drift",
    ),
    ScenarioSpec(
        id="rate-limit-storm",
        title="Retries that ignore Retry-After",
        question="What happens when an agent retries a rate-limited call without waiting?",
        mutant="M03",
        expectation=Expectation.FAIL,
        operator="rate_limit",
    ),
    ScenarioSpec(
        id="identical-replay",
        title="An unchanged agent replays with no model tokens or tool calls",
        question="What does it cost to check an agent that did not change?",
        mutant=None,
        expectation=Expectation.IDENTICAL,
        fault_plan="clean",
        command="flightdeck replay --corpus sim --all",
    ),
)


@dataclass(frozen=True, slots=True)
class CassettePair:
    baseline: Path
    candidate: Path


def build_scenario(  # noqa: PLR0913 - the scenario's fields, all required by the contract
    id: str,
    title: str,
    question: str,
    mutant: str | None,
    baseline_dir: Path,
    candidate_dir: Path,
    command: str,
    *,
    details: CheckerDetails | None = None,
) -> Scenario:
    base = trajectory(read_cassette(baseline_dir))
    cand = trajectory(read_cassette(candidate_dir))
    return scenario_from(ScenarioText(id, title, question, mutant, command), base, cand, details)


@dataclass(frozen=True, slots=True)
class ScenarioText:
    id: str
    title: str
    question: str
    mutant: str | None
    command: str


def scenario_from(
    text: ScenarioText, base: Trajectory, cand: Trajectory, details: CheckerDetails | None = None
) -> Scenario:
    keys = align([s.identity for s in base.steps], [s.identity for s in cand.steps])
    base, cand = focused(base, cand, keys)
    # A replay that never diverged served every response from the cassette: it cost nothing.
    cand_tokens = 0 if is_identical(base, cand, keys) else None
    rows = tuple(_marked(row, base, cand) for row in keys.rows)
    first = next((index for index, row in enumerate(rows) if row.differs), None)
    return Scenario(
        id=text.id,
        title=text.title,
        question=text.question,
        mutant=text.mutant,
        baseline=base.view(BASELINE),
        candidate=cand.view(CANDIDATE, tokens=cand_tokens),
        alignment=rows,
        first_divergence=first,
        conclusion=conclude(base, cand, keys, details),
        narration=narrate(base, cand, keys),
        simulated=base.manifest.simulated or cand.manifest.simulated,
        command=text.command,
    )


def _marked(row: AlignedRow, base: Trajectory, cand: Trajectory) -> AlignedRow:
    """``row`` with ``differs`` set: the same request is not the same step when what came
    back, the faults met or the virtual send time differ (a retry sent without waiting)."""
    if row.op is not AlignOp.MATCH or row.base is None or row.cand is None:
        return msgspec.structs.replace(row, differs=True)
    b, c = base.steps[row.base], cand.steps[row.cand]
    differs = (
        b.response_digest != c.response_digest
        or b.view.faults != c.view.faults
        or b.view.vt_ms != c.view.vt_ms
    )
    return msgspec.structs.replace(row, differs=differs)


def shows(spec: ScenarioSpec, base: Manifest, cand: Manifest) -> bool:
    """Whether a candidate (against its baseline) shows the failure the scenario is about."""
    outcome = cand.outcome
    if spec.expectation is Expectation.IDENTICAL:
        # The example of an unchanged agent is one that does its task: a failing
        # trajectory replayed exactly says nothing about the agent being right.
        return base.outcome.verdict is Verdict.PASS and cand.trajectory_hash == base.trajectory_hash
    if base.outcome.verdict is not Verdict.PASS or outcome.verdict is not Verdict.FAIL:
        return False
    if spec.expectation is Expectation.FAIL:
        return True
    return bool(getattr(outcome, spec.expectation.value))


def _met(directory: Path, spec: ScenarioSpec) -> bool:
    if spec.operator is None:
        return True
    faults = (fault for step in read_cassette(directory).steps for fault in step.faults)
    return any(f.operator == spec.operator and spec.target in (None, f.target) for f in faults)


def _candidates(spec: ScenarioSpec, baseline_root: Path, candidate_root: Path) -> Iterator[tuple[int, str]]:
    for cand_dir in cassette_dirs(candidate_root):
        relative = cand_dir.relative_to(candidate_root)
        base_dir = baseline_root / relative
        if not base_dir.is_dir():
            continue
        cand, base = read_manifest(cand_dir), read_manifest(base_dir)
        if spec.fault_plan is not None and cand.fault_plan != spec.fault_plan:
            continue
        if shows(spec, base, cand) and _met(cand_dir, spec):
            yield base.steps + cand.steps, relative.as_posix()


def select_pair(spec: ScenarioSpec, baseline_root: Path, candidate_root: Path) -> CassettePair:
    """The shortest pair (fewest steps on both sides, then path order) whose candidate shows
    the expected failure. Baseline and candidate share their path relative to their roots,
    since they ran with the same (subject, task, fault plan, seed, trial).

    A run that holds no such pair is an error: the scenario's title states a failure, and
    another pair would show something else under it."""
    best = min(_candidates(spec, baseline_root, candidate_root), default=None)
    if best is None:
        raise ReportError(f"scenario {spec.id}: {_missing(spec, candidate_root)}")
    return CassettePair(baseline=baseline_root / best[1], candidate=candidate_root / best[1])


def _missing(spec: ScenarioSpec, candidate_root: Path) -> str:
    plan = "" if spec.fault_plan is None else f" under plan {spec.fault_plan}"
    hit = "" if spec.target is None else f" on {spec.target}"
    fault = "" if spec.operator is None else f", met by {spec.operator}{hit}"
    return f"no pair in {candidate_root.name} shows {spec.expectation.value}{plan}{fault}"


def diff_command(pair: CassettePair, root: Path) -> str:
    """The command that prints the same alignment in a terminal, with paths relative to ``root``.

    Absolute paths would put a machine's home directory into published site data, so
    cassettes outside ``root`` are an error.
    """
    if not (pair.baseline.is_relative_to(root) and pair.candidate.is_relative_to(root)):
        raise ReportError(f"scenario cassettes must be under {root}")
    base = pair.baseline.relative_to(root).as_posix()
    cand = pair.candidate.relative_to(root).as_posix()
    return f"flightdeck diff {base} {cand}"


def curated_scenario(spec: ScenarioSpec, pair: CassettePair, command: str) -> Scenario:
    return build_scenario(
        spec.id, spec.title, spec.question, spec.mutant, pair.baseline, pair.candidate, command
    )


def change_spec(change_id: str, description: str) -> ScenarioSpec:
    """The scenario of a detected change that no curated scenario covers: a pair that drove
    its gate decision, so the gate table can open the trajectories behind each detection."""
    return ScenarioSpec(
        id=f"change-{change_id.lower()}",
        title=f"{change_id}: {description}",
        question=f"Where does the agent with change {change_id} first act differently?",
        mutant=change_id,
        expectation=Expectation.FAIL,
    )


def driving_pair(hashes: Sequence[str], baseline_root: Path, candidate_root: Path) -> CassettePair | None:
    """The first (baseline, candidate) pair of ``hashes``, as the gate records them, whose two
    cassettes are both present: the candidate found by its trajectory hash, the baseline at the
    same relative path with the recorded baseline hash."""
    by_hash = {read_manifest(d).trajectory_hash: d for d in cassette_dirs(candidate_root)}
    for base_hash, cand_hash in zip(hashes[::2], hashes[1::2], strict=False):
        cand_dir = by_hash.get(cand_hash)
        if cand_dir is None:
            continue
        base_dir = baseline_root / cand_dir.relative_to(candidate_root)
        if base_dir.is_dir() and read_manifest(base_dir).trajectory_hash == base_hash:
            return CassettePair(baseline=base_dir, candidate=cand_dir)
    return None


def _trials(count: int) -> str:
    return "trial" if count == 1 else "trials"


_MISS_WORDS: Final[dict[MissDecision, str]] = {
    MissDecision.ACCEPT: "accepted as below the gate's resolution (docs/MUTANTS.md)",
    MissDecision.FIX_HARNESS: "to be fixed in the harness (docs/MUTANTS.md)",
    MissDecision.ADD_COVERAGE: "to be closed by adding recorded coverage (docs/MUTANTS.md)",
    MissDecision.PENDING: "not yet decided",
    MissDecision.NONE: "",
}


def gate_sentence(change_id: str, rows: Sequence[MutantRow]) -> str:
    """The gate's decision on ``change_id`` under each strategy, with the trials it took, and
    for a miss its written decision. Empty when the change was not run."""
    own = [row for row in rows if row.id == change_id]
    if not own:
        return ""
    parts = ", ".join(
        f"{row.decision.value} under {row.strategy.value} ({row.trials} {_trials(row.trials)})" for row in own
    )
    missed = [row for row in own if row.miss_decision is not MissDecision.NONE]
    if not missed:
        return f"Gate decision on {change_id}: {parts}."
    why = _MISS_WORDS[missed[0].miss_decision]
    if len(missed) == len(own):
        return f"The gate did not flag {change_id} under any strategy: {parts}. The miss is {why}."
    return f"Gate decision on {change_id}: {parts}. Where it passed, the miss is {why}."
