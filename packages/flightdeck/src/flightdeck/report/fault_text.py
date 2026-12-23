"""What each fault operator does, in words (docs/SUBJECTS.md section 3).

One phrase per operator and mode, completed with the target and parameters the
fault was recorded with. Narration never describes a fault any other way.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from typing import Final

from flightdeck.contracts.results import FaultMark
from flightdeck.report.text import as_list, as_mapping, compact, decode_json

_PRESENT: Final[str] = "_present"
"""The field names of the recorded response, added to the parameters a phrase gets."""

type Phrase = Callable[[str, Mapping[str, object]], str]


def fault_params(mark: FaultMark) -> Mapping[str, object]:
    return as_mapping(decode_json(mark.params_text)) if mark.params_text else {}


def _seconds(params: Mapping[str, object]) -> str:
    value = params.get("retry_after_s")
    return f" for {compact(value)} s" if isinstance(value, int | float) else ""


def _rate_limit(target: str, params: Mapping[str, object]) -> str:
    return f"rate-limits the call to {target}{_seconds(params)}"


def _malformed(target: str, params: Mapping[str, object]) -> str:
    mode = params.get("mode")
    if mode == "invalid_json":
        return f"cuts the response from {target} mid-object"
    if mode == "wrong_types":
        return f"replaces the structured result from {target} with a string"
    return f"corrupts the response from {target}"


def _truncate(target: str, params: Mapping[str, object]) -> str:
    if params.get("mode") == "bytes":
        return f"cuts the response body from {target}"
    return f"keeps only the first half of the items from {target} while total_count stays the same"


def _drop_cursor(target: str, params: Mapping[str, object]) -> str:
    if params.get("mode") == "repeat":
        return f"makes {target} return the cursor of the request again"
    return f"removes next_cursor from the {target} page"


def _keys(value: object) -> Iterator[str]:
    if isinstance(value, dict):
        yield from value
        value = list(value.values())
    for item in as_list(value):
        yield from _keys(item)


def _schema_drift(target: str, params: Mapping[str, object]) -> str:
    renames = as_mapping(params.get("renames"))
    present = params.get(_PRESENT)
    if renames and isinstance(present, frozenset):
        renames = {old: new for old, new in renames.items() if new in present}
        if not renames:
            return f"renames fields that the {target} response does not have"
    if renames:
        pairs = ", ".join(f"{old} to {compact(new)}" for old, new in renames.items())
        return f"renames fields in the {target} response ({pairs})"
    return f"changes field types in the {target} response"


_TOOL: Final[Mapping[str, Phrase]] = {
    "timeout_before_commit": lambda t, _p: f"times out the call to {t} before it reaches the server",
    "timeout_after_commit": lambda t, _p: f"withholds the response to {t} after the server committed it",
    "rate_limit": _rate_limit,
    "server_error": lambda t, _p: f"answers the call to {t} with a server error",
    "malformed": _malformed,
    "truncate": _truncate,
    "drop_cursor": _drop_cursor,
    "schema_drift": _schema_drift,
    "stale_read": lambda t, _p: f"serves {t} an earlier response to the same request",
    "latency": lambda t, _p: f"delays {t} without changing the bytes",
}

_MODEL: Final[Mapping[str, Phrase]] = {
    "timeout": lambda _t, _p: "times out the model request with HTTP 504",
    "rate_limit": lambda _t, p: f"answers the model request with HTTP 429{_seconds(p)}",
    "server_error": lambda _t, _p: "answers the model request with a server error",
    "length_cutoff": lambda _t, _p: "cuts the model response short with finish_reason length",
    "malformed_tool_call": lambda _t, _p: "breaks the arguments of the model's first tool call",
}


def fault_action(mark: FaultMark, received: Mapping[str, object] | None = None) -> str:
    """For example "withholds the response to issue_refund after the server committed it
    (timeout_after_commit)". The operator name always ends the phrase so a reader can
    look it up. A plan lists every rename it knows; with the recorded response, only those
    that occur in it are told."""
    table = _MODEL if mark.channel == "model" else _TOOL
    phrase = table.get(mark.operator)
    params = fault_params(mark)
    if received:
        params = {**params, _PRESENT: frozenset(_keys(received))}
    text = phrase(mark.target, params) if phrase else f"applies {mark.operator} to {mark.target}"
    return f"{text} ({mark.operator})"


def tool_operators() -> tuple[str, ...]:
    return tuple(_TOOL)


def model_operators() -> tuple[str, ...]:
    return tuple(_MODEL)
