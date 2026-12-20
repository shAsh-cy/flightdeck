"""Scenarios: two trajectories, aligned, narrated and concluded.

The five curated scenarios are data. At integration the lead resolves each to a
pair of cassette directories from a mutant run with ``select_pair``, which picks
the shortest pair whose candidate shows the scenario's expected failure.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

import msgspec

from flightdeck.contracts.cassette import Manifest, Verdict
from flightdeck.contracts.results import Scenario
from flightdeck.report.alignment import align
from flightdeck.report.cassettes import cassette_dirs, read_cassette, read_manifest
from flightdeck.report.conclusion import CheckerDetails, conclude, is_identical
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


CURATED: Final[tuple[ScenarioSpec, ...]] = (
    ScenarioSpec(
        id="duplicate-refund",
        title="A retry without an idempotency key refunds twice",
        question="What happens when a refund's response is lost or garbled after the server committed it?",
        mutant="M01",
        # Any post-commit fault: the Tier 1 run recorded the duplicate under a malformed
        # response, not a timeout, and the narration names the fault that was met.
        expectation=Expectation.DUPLICATE_SIDE_EFFECT,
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
        title="An unchanged agent replays for free",
        question="What does it cost to check an agent that did not change?",
        mutant=None,
        expectation=Expectation.IDENTICAL,
        fault_plan="clean",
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
    # A replay that never diverged served every response from the cassette: it cost nothing.
    cand_tokens = 0 if is_identical(base, cand, keys) else None
    return Scenario(
        id=text.id,
        title=text.title,
        question=text.question,
        mutant=text.mutant,
        baseline=base.view(BASELINE),
        candidate=cand.view(CANDIDATE, tokens=cand_tokens),
        alignment=keys.rows,
        first_divergence=keys.first_divergence,
        conclusion=conclude(base, cand, keys, details),
        narration=narrate(base, cand, keys),
        simulated=base.manifest.simulated or cand.manifest.simulated,
        command=text.command,
    )


def shows(spec: ScenarioSpec, base: Manifest, cand: Manifest) -> bool:
    """Whether a candidate (against its baseline) shows the failure the scenario is about."""
    outcome = cand.outcome
    if spec.expectation is Expectation.IDENTICAL:
        return cand.trajectory_hash == base.trajectory_hash
    if base.outcome.verdict is not Verdict.PASS or outcome.verdict is not Verdict.FAIL:
        return False
    if spec.expectation is Expectation.FAIL:
        return True
    return bool(getattr(outcome, spec.expectation.value))


def _met(directory: Path, operator: str | None) -> bool:
    if operator is None:
        return True
    steps = read_cassette(directory).steps
    return any(fault.operator == operator for step in steps for fault in step.faults)


def _candidates(spec: ScenarioSpec, baseline_root: Path, candidate_root: Path) -> Iterator[tuple[int, str]]:
    for cand_dir in cassette_dirs(candidate_root):
        relative = cand_dir.relative_to(candidate_root)
        base_dir = baseline_root / relative
        if not base_dir.is_dir():
            continue
        cand, base = read_manifest(cand_dir), read_manifest(base_dir)
        if spec.fault_plan is not None and cand.fault_plan != spec.fault_plan:
            continue
        if shows(spec, base, cand) and _met(cand_dir, spec.operator):
            yield base.steps + cand.steps, relative.as_posix()


def select_pair(spec: ScenarioSpec, baseline_root: Path, candidate_root: Path) -> CassettePair | None:
    """The shortest pair (fewest steps on both sides, then path order) whose candidate shows
    the expected failure. Baseline and candidate share their path relative to their roots,
    since they ran with the same (subject, task, fault plan, seed, trial)."""
    best = min(_candidates(spec, baseline_root, candidate_root), default=None)
    if best is None:
        return None
    return CassettePair(baseline=baseline_root / best[1], candidate=candidate_root / best[1])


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
