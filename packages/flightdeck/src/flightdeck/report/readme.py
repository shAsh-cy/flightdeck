"""The results block of README.md, between its RESULTS markers.

Every number in it is read from site data built from results/; nothing here
computes or rounds a measurement of its own.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Final

from flightdeck.contracts.results import SIMULATED_NOTICE, Evidence, KPoint, ReliabilityReport
from flightdeck.report.markers import update_file

BEGIN: Final[str] = "<!-- RESULTS:BEGIN -->"
END: Final[str] = "<!-- RESULTS:END -->"
HEADLINE_K: Final[tuple[int, ...]] = (1, 8)


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _evidence_rows(evidence: Evidence) -> list[str]:
    rows = ["| Claim | Value | Command | Source |", "|---|---|---|---|"]
    for item in evidence.items:
        value = f"{item.value} (simulated model)" if item.simulated else item.value
        rows.append(f"| {_cell(item.label)} | {_cell(value)} | `{item.command}` | `{item.source}` |")
    return rows


def _down(x: float) -> float:
    """Rounded down to two places: an interval printed shorter is never narrower than measured."""
    return math.floor(round(x * 100, 6)) / 100


def _up(x: float) -> float:
    return math.ceil(round(x * 100, 6)) / 100


def _k_text(points: tuple[KPoint, ...], k: int) -> str:
    point = next((p for p in points if p.k == k), None)
    if point is None:
        return "not enough trials"
    iv = point.interval
    return f"{iv.estimate:.2f} [{_down(iv.lo):.2f}, {_up(iv.hi):.2f}], {point.n_tasks} tasks"


def _reliability_rows(report: ReliabilityReport) -> list[str]:
    rows = []
    if report.series:
        rows += ["| Model | Fault rate | pass^1 | pass^8 | Errored |", "|---|---|---|---|---|"]
    for series in report.series:
        model = f"{series.model} (simulated)" if series.simulated else series.model
        hat = [_k_text(series.pass_hat_k, k) for k in HEADLINE_K]
        rows.append(
            f"| {_cell(model)} | {series.fault_rate:.0%} | {hat[0]} | {hat[1]} | {series.errored_trials} |"
        )
    commands = sorted({series.command for series in report.series})
    if commands:
        listed = ", ".join(f"`{command}`" for command in commands)
        rows += [
            "",
            f"Command: {listed}; read from `cassettes/sim` and `results/experiments/` into "
            "`site/data/reliability.json` by `flightdeck report`.",
        ]
    if rows and report.not_run:
        rows.append("")
    rows += [
        f"- {entry.experiment}: not run. Command: `{entry.command}`. Duration: {entry.estimated_duration}."
        for entry in report.not_run
    ]
    return rows


def render_results_block(evidence: Evidence, reliability: ReliabilityReport, data_commit: str) -> str:
    lines = [*_evidence_rows(evidence), ""]
    reliability_rows = _reliability_rows(reliability)
    if reliability_rows:
        lines += ["Reliability (pass^k with 95% task-level bootstrap intervals):", "", *reliability_rows, ""]
    if any(item.simulated for item in evidence.items) or any(s.simulated for s in reliability.series):
        lines.append(f"Rows marked simulated: {SIMULATED_NOTICE}.")
    lines.append(f"Data from commit {data_commit}. Regenerate with `flightdeck report --readme`.")
    return "\n".join(lines) + "\n"


def update_readme(path: Path, block: str) -> bool:
    """Replace the text between the RESULTS markers. Idempotent; MarkerError if they are missing."""
    return update_file(path, BEGIN, END, block)
