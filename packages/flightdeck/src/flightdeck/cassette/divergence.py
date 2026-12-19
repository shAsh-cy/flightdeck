"""The structured diff carried by ReplayDivergenceError.

It answers "what did the agent do differently": the recorded request at the
same step, the recorded requests with the same method or tool name, the actual
request, and a field-level diff of the normalised values (so fields that
normalisation ignores never show up as differences). Everything in it comes
from redacted frames.
"""

from __future__ import annotations

from typing import Final, Protocol, runtime_checkable

from flightdeck.cassette.normalise import normalise
from flightdeck.cassette.records import frame_from_message
from flightdeck.contracts.cassette import StepRecord
from flightdeck.contracts.errors import CassetteError
from flightdeck.contracts.ports import TrajectoryReader
from flightdeck_core.types import Context, Direction, Frame

__all__ = ["MAX_FIELD_CHANGES", "MAX_LISTED", "RequestFrames", "divergence_diff", "field_diff"]

MAX_LISTED: Final[int] = 20
"""Recorded requests listed under ``same_target``."""
MAX_FIELD_CHANGES: Final[int] = 50

type Target = tuple[str | None, str | None]
type Change = dict[str, object]


@runtime_checkable
class RequestFrames(Protocol):
    """Readers that can rebuild recorded requests, blobs included.

    TrajectoryReader only promises responses; FilesystemTrajectoryReader offers
    this too. Without it, a request stored as a blob is described by reference.
    """

    def request_frame(self, record: StepRecord) -> Frame: ...


def divergence_diff(reader: TrajectoryReader, ctx: Context, request: Frame) -> dict[str, object]:
    actual_value = normalise(ctx.channel, request)
    target = _target(request.method, actual_value)
    values = {
        record.step: _request_value(reader, record)
        for record in reader.steps()
        if record.channel == ctx.channel or record.step == ctx.step_index
    }
    records = [record for record in reader.steps() if record.step in values]
    at_step = next((record for record in records if record.step == ctx.step_index), None)
    same = [
        r for r in records if r.channel == ctx.channel and _target(r.request.method, values[r.step]) == target
    ]
    base = at_step if at_step is not None and at_step.channel == ctx.channel else next(iter(same), None)
    actual = {"kind": request.kind.value, "method": target[0], "tool": target[1], "request": actual_value}
    return {
        "step_index": ctx.step_index,
        "channel": ctx.channel.value,
        "key": ctx.request_key,
        "occurrence": ctx.occurrence,
        "actual": actual,
        "recorded_at_step": None if at_step is None else _described(at_step, values[at_step.step]),
        "same_target": [_summary(record, values[record.step]) for record in same[:MAX_LISTED]],
        "same_target_total": len(same),
        "compared_with_step": None if base is None else base.step,
        "field_diff": [] if base is None else field_diff(values[base.step], actual_value),
    }


def field_diff(recorded: object, actual: object) -> list[Change]:
    """JSON-pointer changes from ``recorded`` to ``actual``, at most MAX_FIELD_CHANGES.

    Iterative, so arbitrarily deep values cannot exhaust the stack.
    """
    changes: list[Change] = []
    stack: list[tuple[str, object, object]] = [("", recorded, actual)]
    while stack and len(changes) < MAX_FIELD_CHANGES:
        path, old, new = stack.pop()
        if isinstance(old, dict) and isinstance(new, dict):
            _compare_members(path, old, new, changes, stack)
        elif isinstance(old, list) and isinstance(new, list):
            _compare_items(path, old, new, changes, stack)
        elif type(old) is not type(new) or old != new:
            changes.append({"path": path, "change": "changed", "recorded": old, "actual": new})
    return sorted(changes[:MAX_FIELD_CHANGES], key=lambda change: str(change["path"]))


def _compare_members(
    path: str,
    old: dict[str, object],
    new: dict[str, object],
    changes: list[Change],
    stack: list[tuple[str, object, object]],
) -> None:
    for key in sorted(old.keys() | new.keys(), reverse=True):
        at = f"{path}/{_escape(key)}"
        if key not in new:
            changes.append({"path": at, "change": "removed", "recorded": old[key]})
        elif key not in old:
            changes.append({"path": at, "change": "added", "actual": new[key]})
        else:
            stack.append((at, old[key], new[key]))


def _compare_items(
    path: str,
    old: list[object],
    new: list[object],
    changes: list[Change],
    stack: list[tuple[str, object, object]],
) -> None:
    for index in reversed(range(max(len(old), len(new)))):
        at = f"{path}/{index}"
        if index >= len(new):
            changes.append({"path": at, "change": "removed", "recorded": old[index]})
        elif index >= len(old):
            changes.append({"path": at, "change": "added", "actual": new[index]})
        else:
            stack.append((at, old[index], new[index]))


def _request_value(reader: TrajectoryReader, record: StepRecord) -> object:
    if isinstance(reader, RequestFrames):
        return normalise(record.channel, reader.request_frame(record))
    body = record.request.body
    if body.blob is not None:
        return {"blob": body.blob, "size": body.size}
    frame = frame_from_message(record.channel, Direction.TO_UPSTREAM, record.request, (), _no_blob)
    return normalise(record.channel, frame)


def _target(method: str | None, value: object) -> Target:
    """(method, tool name): the tool name is params.name when the request has one."""
    params = value.get("params") if isinstance(value, dict) else None
    name = params.get("name") if isinstance(params, dict) else None
    return method, name if isinstance(name, str) else None


def _summary(record: StepRecord, value: object) -> dict[str, object]:
    method, tool = _target(record.request.method, value)
    return {
        "step": record.step,
        "key": record.key,
        "occurrence": record.occurrence,
        "method": method,
        "tool": tool,
    }


def _described(record: StepRecord, value: object) -> dict[str, object]:
    return {
        **_summary(record, value),
        "channel": record.channel.value,
        "kind": record.request.kind.value,
        "request": value,
    }


def _escape(key: str) -> str:
    return key.replace("~", "~0").replace("/", "~1")


def _no_blob(digest: str) -> bytes:  # pragma: no cover - blob bodies are handled before this
    raise CassetteError(f"blob {digest} reached the inline body path")
