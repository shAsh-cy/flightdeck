"""Trajectory views: recorded step records turned into what the UI and narration show.

A view is a summary. Each StepFacts keeps, next to the StepView, what narration needs
from the record (arguments, the response digest, the request and response before they
were cut), so two sides are compared in full and not by their excerpts.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from flightdeck.canonical.hashing import sha256_hex
from flightdeck.canonical.json import canonical
from flightdeck.contracts.cassette import Manifest, Message, StepRecord
from flightdeck.contracts.results import FaultMark, StepKind, StepStatus, StepView, TrajectoryView
from flightdeck.report.cassettes import BlobLoader, Cassette, body_bytes, body_text
from flightdeck.report.text import as_list, as_mapping, compact, decode_json, format_arguments, shorten
from flightdeck_core.chatstream import assemble, is_event_stream, parse_stream
from flightdeck_core.types import Channel, FrameKind, InjectedFault

KEY_CHARS: Final[int] = 12
MODEL_TITLE: Final[str] = "model"
TOOLS_CALL: Final[str] = "tools/call"
FINAL_STATUS_TOOL: Final[str] = "final_status"
HTTP_ERROR: Final[int] = 400


@dataclass(frozen=True, slots=True)
class FinalCall:
    """A model response that calls the ``final_status`` pseudo-tool."""

    status: str
    summary: str


@dataclass(frozen=True, slots=True)
class Summary:
    text: str
    error: bool = False


@dataclass(frozen=True, slots=True)
class StepFacts:
    view: StepView
    identity: str
    """What alignment compares: channel and request key."""
    response_digest: str
    """sha256 of the response status and bytes; empty for notifications."""
    arguments: Mapping[str, object]
    """Tool call arguments; empty for other steps."""
    final: FinalCall | None
    tokens: int | None
    """prompt plus completion tokens from the response's usage, None when absent."""
    request: str
    """The request text of the view, uncut."""
    response: str
    """The response text of the view, uncut."""
    sent: Mapping[str, object]
    """The parsed request body; empty when it is not a JSON object."""
    received: Mapping[str, object]
    """The parsed response body; empty when it is not a JSON object (a stream, a cut body)."""


@dataclass(frozen=True, slots=True)
class Trajectory:
    manifest: Manifest
    steps: tuple[StepFacts, ...]

    def tokens(self) -> int:
        """Usage reported in model responses; the outcome's totals when no response had usage."""
        counted = [step.tokens for step in self.steps if step.tokens is not None]
        if counted:
            return sum(counted)
        return self.manifest.outcome.prompt_tokens + self.manifest.outcome.completion_tokens

    def view(self, label: str, tokens: int | None = None) -> TrajectoryView:
        manifest = self.manifest
        return TrajectoryView(
            id=manifest.trajectory_hash,
            label=label,
            subject=manifest.subject,
            task=manifest.task,
            agent=manifest.agent,
            model=manifest.model,
            simulated=manifest.simulated,
            fault_plan=manifest.fault_plan,
            seed=manifest.seed,
            trial=manifest.trial,
            outcome=manifest.outcome,
            steps=tuple(step.view for step in self.steps),
            tokens=self.tokens() if tokens is None else tokens,
        )


def trajectory(cassette: Cassette) -> Trajectory:
    steps = tuple(step_facts(index, record, cassette.blobs) for index, record in enumerate(cassette.steps))
    return Trajectory(manifest=cassette.manifest, steps=steps)


def fault_mark(fault: InjectedFault) -> FaultMark:
    params = canonical(fault.params).decode("utf-8") if fault.params else ""
    return FaultMark(
        operator=fault.operator, channel=fault.channel.value, target=fault.target, params_text=params
    )


def _identity(record: StepRecord, request_text: str) -> str:
    if record.key:
        return f"{record.channel.value}:{record.key}"
    # Frames without a key (unknown frames) are compared by their exact bytes.
    return f"{record.channel.value}:body:{sha256_hex(request_text.encode('utf-8'))}"


def _response_digest(response: Message | None, blobs: BlobLoader) -> str:
    if response is None:
        return ""
    status = str(response.status or 0).encode("ascii")
    return sha256_hex(status + b"\x00" + body_bytes(response.body, blobs))


def step_kind(record: StepRecord) -> StepKind:
    if record.request.kind is FrameKind.NOTIFICATION:
        return StepKind.NOTIFICATION
    method = record.request.method or ""
    if record.channel is Channel.MODEL and method.endswith("/chat/completions"):
        return StepKind.MODEL_CALL
    if record.channel is Channel.TOOL and method == TOOLS_CALL:
        return StepKind.TOOL_CALL
    return StepKind.OTHER


def step_facts(index: int, record: StepRecord, blobs: BlobLoader) -> StepFacts:
    request_text = body_text(record.request.body, blobs)
    request = as_mapping(decode_json(request_text))
    response_text = "" if record.response is None else body_text(record.response.body, blobs)
    kind = step_kind(record)
    parts = _PARTS[kind](record, _Raw(request, request_text, response_text))
    faults = tuple(fault_mark(fault) for fault in record.faults)
    view = StepView(
        index=index,
        channel=record.channel.value,
        kind=kind,
        key=record.key[:KEY_CHARS],
        title=parts.title,
        request_text=shorten(parts.request.text),
        response_text=shorten(parts.response.text),
        status=_status(faults, parts.response),
        faults=faults,
        vt_ms=record.vt_ms,
    )
    return StepFacts(
        view=view,
        identity=_identity(record, request_text),
        response_digest=_response_digest(record.response, blobs),
        arguments=parts.arguments,
        final=parts.final,
        tokens=parts.tokens,
        request=parts.request.text,
        response=parts.response.text,
        sent=request,
        received=as_mapping(decode_json(response_text)),
    )


def _status(faults: Sequence[FaultMark], response: Summary) -> StepStatus:
    if faults:
        return StepStatus.FAULT
    return StepStatus.ERROR if response.error else StepStatus.OK


@dataclass(frozen=True, slots=True)
class _Parts:
    title: str
    request: Summary
    response: Summary
    arguments: Mapping[str, object]
    final: FinalCall | None = None
    tokens: int | None = None


@dataclass(frozen=True, slots=True)
class _Raw:
    request: Mapping[str, object]
    """The parsed request, empty when it is not a JSON object."""
    request_text: str
    response_text: str


def _tool_parts(record: StepRecord, raw: _Raw) -> _Parts:
    params = as_mapping(raw.request.get("params"))
    arguments = as_mapping(params.get("arguments"))
    name = params.get("name")
    return _Parts(
        title=name if isinstance(name, str) and name else TOOLS_CALL,
        request=Summary(format_arguments(arguments)),
        response=_jsonrpc_response(record, raw.response_text),
        arguments=arguments,
    )


def _other_parts(record: StepRecord, raw: _Raw) -> _Parts:
    # Protocol metadata in _meta is the same on every request and says nothing to a reader.
    params = {key: value for key, value in as_mapping(raw.request.get("params")).items() if key != "_meta"}
    request = format_arguments(params) if params else ("" if raw.request else raw.request_text)
    return _Parts(
        title=record.request.method or "unknown",
        request=Summary(request),
        response=_jsonrpc_response(record, raw.response_text),
        arguments={},
    )


def _jsonrpc_response(record: StepRecord, text: str) -> Summary:
    if record.response is None:
        return Summary("")
    parsed = decode_json(text)
    if not isinstance(parsed, dict):
        return Summary(f"invalid JSON: {text}", error=True)
    if "error" in parsed:
        error = as_mapping(parsed["error"])
        return Summary(f"error {compact(error.get('code'))}: {compact(error.get('message'))}", error=True)
    return _result_summary(parsed.get("result"))


def _result_summary(value: object) -> Summary:
    result = as_mapping(value)
    if result.get("isError") is True:
        return Summary(f"tool error: {_first_text(result)}", error=True)
    if "structuredContent" in result:
        return Summary(compact(result["structuredContent"]))
    if "content" in result:
        return Summary(_first_text(result))
    return Summary(compact(value))


def _first_text(result: Mapping[str, object]) -> str:
    for item in as_list(result.get("content")):
        text = as_mapping(item).get("text")
        if isinstance(text, str):
            return text
    return ""


def _model_parts(record: StepRecord, raw: _Raw) -> _Parts:
    messages = as_list(raw.request.get("messages"))
    last = as_mapping(messages[-1]) if messages else {}
    request_summary = f"{len(messages)} messages; last {compact(last.get('role'))}: {_content(last)}"
    streamed = record.response is not None and is_event_stream(record.response.headers)
    if streamed:
        parsed: Mapping[str, object] = assemble(parse_stream(raw.response_text.encode("utf-8")))
    else:
        parsed = as_mapping(decode_json(raw.response_text))
    summary, final = _model_response(record, parsed, raw.response_text)
    if streamed:
        summary = Summary(f"{summary.text} (streamed)", error=summary.error)
    usage = as_mapping(parsed.get("usage"))
    tokens = _usage_tokens(usage)
    return _Parts(
        title=MODEL_TITLE,
        request=Summary(request_summary),
        response=summary,
        arguments={},
        final=final,
        tokens=tokens,
    )


def _content(message: Mapping[str, object]) -> str:
    content = message.get("content")
    if content is None:
        return ""
    return compact(content)


def _usage_tokens(usage: Mapping[str, object]) -> int | None:
    counts = [usage.get("prompt_tokens"), usage.get("completion_tokens")]
    numbers = [count for count in counts if isinstance(count, int) and not isinstance(count, bool)]
    return sum(numbers) if numbers else None


def _model_response(
    record: StepRecord, parsed: Mapping[str, object], text: str
) -> tuple[Summary, FinalCall | None]:
    if record.response is None:
        return Summary(""), None
    status = record.response.status or 200
    if status >= HTTP_ERROR:
        message = as_mapping(parsed.get("error")).get("message")
        return Summary(f"HTTP {status}: {compact(message) if message else text}", error=True), None
    if not parsed:
        return Summary(f"invalid JSON: {text}", error=True), None
    choice = as_mapping(as_list(parsed.get("choices"))[0]) if as_list(parsed.get("choices")) else {}
    message = as_mapping(choice.get("message"))
    calls = [_tool_call(as_mapping(call)) for call in as_list(message.get("tool_calls"))]
    final = next((call[2] for call in calls if call[2] is not None), None)
    body = "; ".join(call[0] for call in calls) if calls else _content(message)
    reason = choice.get("finish_reason")
    if reason not in (None, "stop", "tool_calls"):
        body = f"{body} (finish_reason {compact(reason)})"
    return Summary(body, error=any(call[1] for call in calls)), final


def _tool_call(call: Mapping[str, object]) -> tuple[str, bool, FinalCall | None]:
    """(display text, whether the arguments are invalid JSON, the final_status call if it is one)."""
    function = as_mapping(call.get("function"))
    name = compact(function.get("name"))
    raw = function.get("arguments")
    parsed = decode_json(raw) if isinstance(raw, str) else raw
    if not isinstance(parsed, dict):
        return f"{name}(invalid arguments: {compact(raw)})", True, None
    if name == FINAL_STATUS_TOOL:
        final = FinalCall(status=compact(parsed.get("status")), summary=compact(parsed.get("summary", "")))
        return f"final_status({final.status}): {final.summary}", False, final
    return f"{name}({format_arguments(parsed)})", False, None


_PARTS: Final = {
    StepKind.MODEL_CALL: _model_parts,
    StepKind.TOOL_CALL: _tool_parts,
    StepKind.NOTIFICATION: _other_parts,
    StepKind.OTHER: _other_parts,
}
