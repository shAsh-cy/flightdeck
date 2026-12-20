"""Streamed chat completions: server-sent events of ``chat.completion.chunk`` objects.

A request with ``"stream": true`` is answered with a ``text/event-stream`` body:
events separated by a blank line, each carrying ``data: <chunk JSON>``, and a last
``data: [DONE]``. Flightdeck holds the whole stream as one response body
(docs/ADR/0015-streamed-model-responses.md). This module splits that body into
events without changing a byte, finds the text the chunks spread over several
events (message content, tool-call arguments), lets a caller rewrite that text,
and re-encodes only the events that changed. ``assemble`` gives the
``chat.completion`` object a stream is equivalent to, so readers handle one shape.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Final

import msgspec

from flightdeck_core.types import Header

__all__ = [
    "DONE",
    "EVENT_STREAM",
    "PIECE_CHARS",
    "Fragment",
    "RunKey",
    "StreamEvent",
    "asks_to_stream",
    "assemble",
    "choices_of",
    "completion_stream",
    "encode_stream",
    "is_event_stream",
    "keep_window",
    "parse_stream",
    "split_events",
    "stream_usage",
    "text_runs",
    "wants_usage",
]

EVENT_STREAM: Final = "text/event-stream"
DONE: Final = "[DONE]"
PIECE_CHARS: Final = 16
"""Characters of content or arguments per chunk in streams built by completion_stream."""

_DATA: Final = b"data:"
_BLANK: Final = frozenset({b"\n", b"\r\n", b"\r"})
_DECODER: Final = msgspec.json.Decoder()
_ENCODER: Final = msgspec.json.Encoder()

type RunKey = tuple[int | str, ...]
"""Which text a run of fragments makes up: ``(choice, field)`` for a delta field such as
content, ``(choice, "tool_calls", call, field)`` for a tool call's name or arguments."""


class _StreamFlag(msgspec.Struct):
    stream: object = False


_STREAM: Final = msgspec.json.Decoder(_StreamFlag)


def asks_to_stream(body: bytes) -> bool:
    """True when a chat request body sets ``"stream": true``."""
    try:
        return _STREAM.decode(body).stream is True
    except msgspec.DecodeError:
        return False


def wants_usage(request: Mapping[str, object]) -> bool:
    """True when a streamed request asks for the usage chunk (``stream_options.include_usage``)."""
    options = request.get("stream_options")
    return isinstance(options, dict) and options.get("include_usage") is True


def is_event_stream(headers: Iterable[Header]) -> bool:
    """True when the content-type header names text/event-stream."""
    for name, value in headers:
        if name.lower() == "content-type":
            return value.split(";", 1)[0].strip().lower() == EVENT_STREAM
    return False


@dataclass(slots=True)
class StreamEvent:
    """One event: its exact bytes and, when its data is a JSON object, the decoded chunk.

    A caller that edits ``chunk`` or ``lines`` sets ``edited`` so encode_stream writes the
    event again; an event that is not edited is written as its original bytes.
    """

    raw: bytes
    lines: list[bytes]
    data: str | None
    chunk: dict[str, object] | None
    edited: bool = False

    @property
    def complete(self) -> bool:
        """Whether the event ends with its blank line; the last event of a cut stream does not."""
        return bool(self.lines) and self.lines[-1] in _BLANK


def split_events(body: bytes) -> list[bytes]:
    """``body`` cut after each blank line. Joined, the pieces are ``body`` exactly; a last
    piece without its blank line (a stream cut short) is kept as it is."""
    pieces: list[bytes] = []
    start = cursor = 0
    for line in body.splitlines(keepends=True):
        cursor += len(line)
        if line in _BLANK:
            pieces.append(body[start:cursor])
            start = cursor
    if start < len(body):
        pieces.append(body[start:])
    return pieces


def _data_of(lines: list[bytes]) -> str | None:
    """The event's data field: its data lines joined by newlines, one leading space removed."""
    values = [line.rstrip(b"\r\n")[len(_DATA) :] for line in lines if line.startswith(_DATA)]
    if not values:
        return None
    try:
        return b"\n".join(value.removeprefix(b" ") for value in values).decode("utf-8")
    except UnicodeDecodeError:
        return None


def _chunk_of(data: str | None) -> dict[str, object] | None:
    if data is None or data == DONE:
        return None
    try:
        value = _DECODER.decode(data)
    except (msgspec.DecodeError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _event(raw: bytes) -> StreamEvent:
    lines = raw.splitlines(keepends=True)
    data = _data_of(lines)
    return StreamEvent(raw=raw, lines=lines, data=data, chunk=_chunk_of(data))


def parse_stream(body: bytes) -> list[StreamEvent]:
    """Every event of ``body`` in order. Never fails: an event whose data is not a JSON
    object has ``chunk`` None and is written back unchanged."""
    return [_event(raw) for raw in split_events(body)]


def _encoded(event: StreamEvent) -> bytes:
    """The event's lines, its data lines replaced by one line holding ``chunk`` when it has one."""
    if event.chunk is None:
        return b"".join(event.lines)
    out: list[bytes] = []
    placed = False
    for line in event.lines:
        if not line.startswith(_DATA):
            out.append(line)
        elif not placed:
            out.append(_DATA + b" " + _ENCODER.encode(event.chunk) + b"\n")
            placed = True
    return b"".join(out)


def encode_stream(events: Iterable[StreamEvent]) -> bytes:
    """The stream as bytes: original bytes for events not edited, re-encoded ones otherwise."""
    return b"".join(_encoded(event) if event.edited else event.raw for event in events)


def choices_of(events: Iterable[StreamEvent]) -> Iterator[tuple[StreamEvent, int, dict[str, object]]]:
    """(event, choice index, choice object) for every choice of every chunk, in order."""
    for event in events:
        choices = event.chunk.get("choices") if event.chunk is not None else None
        if not isinstance(choices, list):
            continue
        for position, choice in enumerate(choices):
            if isinstance(choice, dict):
                index = choice.get("index", position)
                yield event, index if isinstance(index, int) else position, choice


@dataclass(frozen=True, slots=True)
class Fragment:
    """One piece of a run: the string at ``holder[name]`` inside one event's chunk."""

    event: StreamEvent
    holder: dict[str, object]
    name: str

    @property
    def text(self) -> str:
        value = self.holder.get(self.name)
        return value if isinstance(value, str) else ""

    def replace(self, text: str) -> None:
        if text != self.text:
            self.holder[self.name] = text
            self.event.edited = True


def _tool_fragments(event: StreamEvent, choice: int, calls: object) -> Iterator[tuple[RunKey, Fragment]]:
    for position, call in enumerate(calls if isinstance(calls, list) else ()):
        function = call.get("function") if isinstance(call, dict) else None
        if not isinstance(call, dict) or not isinstance(function, dict):
            continue
        index = call.get("index", position)
        for name in ("name", "arguments"):
            if isinstance(function.get(name), str):
                yield (choice, "tool_calls", index, name), Fragment(event, function, name)


def text_runs(events: Iterable[StreamEvent]) -> dict[RunKey, list[Fragment]]:
    """The text each chunk field is spread over, as fragments in stream order.

    Every string member of a delta except ``role`` is a run (content, refusal, a
    reasoning field), and so are each tool call's name and arguments.
    """
    runs: dict[RunKey, list[Fragment]] = {}
    for event, index, choice in choices_of(events):
        delta = choice.get("delta")
        if not isinstance(delta, dict):
            continue
        for name, value in delta.items():
            if name == "tool_calls":
                for key, fragment in _tool_fragments(event, index, value):
                    runs.setdefault(key, []).append(fragment)
            elif name != "role" and isinstance(value, str):
                runs.setdefault((index, name), []).append(Fragment(event, delta, name))
    return runs


def keep_window(fragments: list[Fragment], start: int, end: int) -> None:
    """Rewrite ``fragments`` so that, joined, they are the joined text's ``[start, end)``."""
    offset = 0
    for fragment in fragments:
        text = fragment.text
        low, high = max(start - offset, 0), max(min(end - offset, len(text)), 0)
        fragment.replace(text[low:high] if low < high else "")
        offset += len(text)


@dataclass(slots=True)
class _Assembly:
    head: dict[str, object] = field(default_factory=dict)
    choices: dict[int, dict[str, object]] = field(default_factory=dict)
    messages: dict[int, dict[str, object]] = field(default_factory=dict)
    calls: dict[int, list[dict[str, object]]] = field(default_factory=dict)
    functions: dict[tuple[int, object], tuple[dict[str, object], dict[str, object]]] = field(
        default_factory=dict
    )
    usage: object = None
    error: object = None

    def message(self, index: int) -> dict[str, object]:
        message = self.messages.get(index)
        if message is None:
            message = self.messages[index] = {"role": "assistant", "content": None}
            self.choices[index] = {"index": index, "message": message, "finish_reason": None}
        return message

    def function(self, index: int, key: object) -> tuple[dict[str, object], dict[str, object]]:
        """(call, call["function"]) for tool call ``key`` of choice ``index``, created on first use."""
        found = self.functions.get((index, key))
        if found is not None:
            return found
        function: dict[str, object] = {"name": "", "arguments": ""}
        call: dict[str, object] = {"id": None, "type": "function", "function": function}
        calls = self.calls.get(index)
        if calls is None:
            calls = self.calls[index] = []
            self.message(index)["tool_calls"] = calls
        calls.append(call)
        self.functions[index, key] = (call, function)
        return call, function


def _add_call(assembly: _Assembly, index: int, position: int, raw: object) -> None:
    if not isinstance(raw, dict):
        return
    call, target = assembly.function(index, raw.get("index", position))
    for name in ("id", "type"):
        if isinstance(raw.get(name), str) and raw[name]:
            call[name] = raw[name]
    function = raw.get("function")
    for name in ("name", "arguments"):
        piece = function.get(name) if isinstance(function, dict) else None
        if isinstance(piece, str):
            target[name] = str(target[name]) + piece


def _add_delta(assembly: _Assembly, index: int, delta: dict[str, object]) -> None:
    message = assembly.message(index)
    for name, value in delta.items():
        if name == "role" and isinstance(value, str):
            message["role"] = value
        elif name == "tool_calls" and isinstance(value, list):
            for position, raw in enumerate(value):
                _add_call(assembly, index, position, raw)
        elif isinstance(value, str):
            previous = message.get(name)
            message[name] = (previous if isinstance(previous, str) else "") + value


def _add_chunk(assembly: _Assembly, chunk: dict[str, object]) -> None:
    if not assembly.head:
        assembly.head = {name: chunk.get(name) for name in ("id", "created", "model")}
    if chunk.get("usage") is not None:
        assembly.usage = chunk["usage"]
    if chunk.get("error") is not None:
        assembly.error = chunk["error"]


def assemble(events: Iterable[StreamEvent]) -> dict[str, object]:
    """The ``chat.completion`` object equivalent to a stream of chunks.

    Content and other string delta fields are concatenated per choice, tool calls are
    joined by their index, and the last non-null finish_reason and usage win. A chunk
    carrying ``error`` (some providers report failures mid-stream) sets ``error``.
    """
    assembly = _Assembly()
    listed = [event for event in events if event.chunk is not None]
    for event in listed:
        if event.chunk is not None:
            _add_chunk(assembly, event.chunk)
    for _, index, choice in choices_of(listed):
        delta = choice.get("delta")
        _add_delta(assembly, index, delta if isinstance(delta, dict) else {})
        if choice.get("finish_reason") is not None:
            assembly.choices[index]["finish_reason"] = choice["finish_reason"]
    completion: dict[str, object] = {**assembly.head, "object": "chat.completion"}
    completion["choices"] = [assembly.choices[index] for index in sorted(assembly.choices)]
    if assembly.usage is not None:
        completion["usage"] = assembly.usage
    if assembly.error is not None:
        completion["error"] = assembly.error
    return completion


def stream_usage(events: Iterable[StreamEvent]) -> tuple[int, int] | None:
    """(prompt, completion) tokens from the stream's last usage chunk, or None without one."""
    usage = assemble(events).get("usage")
    if not isinstance(usage, dict):
        return None
    prompt, completion = usage.get("prompt_tokens"), usage.get("completion_tokens")
    if type(prompt) is not int or type(completion) is not int:
        return None
    return prompt, completion


def _pieces(text: str, size: int) -> list[str]:
    return [text[at : at + size] for at in range(0, len(text), size)]


def _call_deltas(position: int, call: object, size: int) -> Iterator[dict[str, object]]:
    function = call.get("function") if isinstance(call, dict) else None
    if not isinstance(call, dict) or not isinstance(function, dict):
        return
    arguments = function.get("arguments")
    head = {"name": function.get("name"), "arguments": ""}
    yield {
        "tool_calls": [{"index": position, "id": call.get("id"), "type": call.get("type"), "function": head}]
    }
    for piece in _pieces(arguments if isinstance(arguments, str) else "", size):
        yield {"tool_calls": [{"index": position, "function": {"arguments": piece}}]}


def _choice_chunks(choice: Mapping[str, object], size: int) -> Iterator[dict[str, object]]:
    index = choice.get("index", 0)
    message = choice.get("message")
    message = message if isinstance(message, dict) else {}
    content = message.get("content")
    deltas: list[dict[str, object]] = [
        {"role": message.get("role", "assistant"), "content": "" if isinstance(content, str) else None}
    ]
    deltas.extend({"content": piece} for piece in _pieces(content if isinstance(content, str) else "", size))
    calls = message.get("tool_calls")
    for position, call in enumerate(calls if isinstance(calls, list) else ()):
        deltas.extend(_call_deltas(position, call, size))
    for delta in deltas:
        yield {"index": index, "delta": delta, "logprobs": None, "finish_reason": None}
    yield {"index": index, "delta": {}, "logprobs": None, "finish_reason": choice.get("finish_reason")}


def completion_stream(
    completion: Mapping[str, object], *, include_usage: bool, piece_chars: int = PIECE_CHARS
) -> bytes:
    """The event stream an OpenAI-compatible server sends for ``completion``.

    Content and arguments go out ``piece_chars`` characters per chunk; with
    ``include_usage`` every chunk carries ``"usage": null`` and a last chunk with no
    choices carries the usage, as ``stream_options.include_usage`` asks.
    """
    head: dict[str, object] = {
        "id": completion.get("id"),
        "object": "chat.completion.chunk",
        "created": completion.get("created"),
        "model": completion.get("model"),
    }
    choices = completion.get("choices")
    chunks = [
        {**head, "choices": [choice_chunk]}
        for choice in (choices if isinstance(choices, list) else ())
        if isinstance(choice, dict)
        for choice_chunk in _choice_chunks(choice, piece_chars)
    ]
    if include_usage:
        chunks = [{**chunk, "usage": None} for chunk in chunks]
        chunks.append({**head, "choices": [], "usage": completion.get("usage")})
    events = [_DATA + b" " + _ENCODER.encode(chunk) + b"\n\n" for chunk in chunks]
    return b"".join(events) + _DATA + b" " + DONE.encode("ascii") + b"\n\n"
