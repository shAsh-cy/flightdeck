"""``flightdeck diff``: two recorded trajectories side by side and where they part."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

from flightdeck.cli.escape import escape_control
from flightdeck.contracts.cassette import Message, StepRecord
from flightdeck.contracts.errors import ConfigError
from flightdeck.contracts.ports import CassetteRef, TrajectoryReader
from flightdeck.contracts.results import AlignOp
from flightdeck.report.alignment import align

_LEAF: Final = re.compile(r"^s(-?\d+)-t(\d+)$")
_PREVIEW: Final = 300


def locate(path: Path) -> tuple[Path, CassetteRef]:
    """(store root, ref) for a cassette directory
    ``<root>/<corpus>/<subject>/<task>/<plan>/s<seed>-t<trial>``."""
    resolved = path.resolve()
    leaf = _LEAF.match(resolved.name)
    if leaf is None or len(resolved.parts) < 6:
        raise ConfigError(
            f"{path} is not a cassette directory (<corpus>/<subject>/<task>/<plan>/s<seed>-t<trial>)"
        )
    plan, task, subject, corpus = (resolved.parents[i].name for i in range(4))
    ref = CassetteRef(
        corpus=corpus,
        subject=subject,
        task=task,
        fault_plan=plan,
        seed=int(leaf.group(1)),
        trial=int(leaf.group(2)),
    )
    return resolved.parents[4], ref


def step_key(record: StepRecord) -> str:
    return f"{record.channel.value}:{record.key}"


def body_preview(message: Message | None) -> str:
    if message is None:
        return "(no response)"
    text = message.body.text
    if text is None:
        return f"(binary body, {message.body.size} bytes)"
    clipped = text if len(text) <= _PREVIEW else text[:_PREVIEW] + "..."
    return escape_control(clipped)


def step_label(record: StepRecord | None) -> str:
    if record is None:
        return ""
    method = escape_control(record.request.method or "-")
    return f"{record.step:>3} {record.channel.value:<5} {method} {record.key[:12]}"


class TrajectoryDiff:
    def __init__(self, base: TrajectoryReader, cand: TrajectoryReader) -> None:
        self.base = list(base.steps())
        self.cand = list(cand.steps())
        alignment = align([step_key(r) for r in self.base], [step_key(r) for r in self.cand])
        self.rows = alignment.rows
        self.first_divergence = alignment.first_divergence

    def _pick(self, steps: list[StepRecord], index: int | None) -> StepRecord | None:
        return None if index is None else steps[index]

    def lines(self) -> list[str]:
        marks = {AlignOp.MATCH: "=", AlignOp.BASE_ONLY: "-", AlignOp.CAND_ONLY: "+"}
        out = []
        for row in self.rows:
            left = step_label(self._pick(self.base, row.base))
            right = step_label(self._pick(self.cand, row.cand))
            out.append(f"{marks[row.op]} {left:<48} | {right}")
        if self.first_divergence is None:
            out.append("no divergence: the trajectories make the same requests")
            return out
        row = self.rows[self.first_divergence]
        out.append(f"first divergence at row {self.first_divergence}")
        for name, steps, index in (("a", self.base, row.base), ("b", self.cand, row.cand)):
            record = self._pick(steps, index)
            request = "(no step)" if record is None else body_preview(record.request)
            out.append(f"  {name} request: {request}")
        return out

    def payload(self) -> dict[str, object]:
        return {
            "rows": [{"op": r.op.value, "base": r.base, "cand": r.cand} for r in self.rows],
            "first_divergence": self.first_divergence,
            "base_steps": len(self.base),
            "cand_steps": len(self.cand),
        }


__all__ = ["TrajectoryDiff", "body_preview", "locate", "step_key"]
