"""Server-sent events as MCP Streamable HTTP uses them, on bytes.

``SseDecoder`` follows the WHATWG event stream rules: lines end with CRLF, LF
or CR; ``data`` lines are joined with LF; a blank line dispatches the event.
The data is kept as the bytes that were on the wire (after the field name and
one optional space), never decoded, so a JSON-RPC message carried in an event
is the same bytes a frame records (invariant I10).
"""

from __future__ import annotations

from typing import Final

import msgspec

from flightdeck_core.errors import FramingError, MessageTooLargeError

__all__ = ["DEFAULT_EVENT", "SseDecoder", "SseEvent", "encode_event"]

DEFAULT_EVENT: Final = "message"
_BOM: Final = b"\xef\xbb\xbf"
_LF: Final = 0x0A


class SseEvent(msgspec.Struct, frozen=True):
    """One dispatched event: its data, its type and the last event id seen."""

    data: bytes
    event: str = DEFAULT_EVENT
    id: str | None = None


def _line_end(buffer: bytearray, start: int) -> tuple[int, int] | None:
    """(end of line, start of next line) for the first line at or after ``start``.

    None when no complete line is buffered. A CR as the last buffered byte may be
    the first half of CRLF, so it ends a line only once the next byte is known.
    """
    cr = buffer.find(b"\r", start)
    lf = buffer.find(b"\n", start)
    if lf >= 0 and (cr < 0 or lf < cr):
        return lf, lf + 1
    if cr < 0:
        return None
    if cr + 1 >= len(buffer):
        return None
    return cr, cr + 2 if buffer[cr + 1] == _LF else cr + 1


class SseDecoder:
    """Incremental decoder: ``feed`` chunks, get the events they complete.

    ``max_event_bytes`` bounds one line and one event's data, so a stream that
    never ends an event cannot grow the buffer without limit.
    """

    __slots__ = ("_buffer", "_data", "_event", "_has_data", "_id", "_limit", "_started")

    def __init__(self, max_event_bytes: int) -> None:
        self._limit = max_event_bytes
        self._buffer = bytearray()
        self._data = bytearray()
        self._has_data = False
        self._event = ""
        self._id: str | None = None
        self._started = False

    def feed(self, chunk: bytes) -> list[SseEvent]:
        """Add ``chunk`` and return every event it completes, in order."""
        self._buffer += chunk
        if not self._started:
            if len(self._buffer) < len(_BOM) and _BOM.startswith(bytes(self._buffer)):
                return []
            if self._buffer.startswith(_BOM):
                del self._buffer[: len(_BOM)]
            self._started = True
        return self._lines()

    def finish(self) -> list[SseEvent]:
        """End of stream. A final CR still ends its line; an event not ended by a blank
        line is discarded, as the event stream rules require."""
        events: list[SseEvent] = []
        if self._buffer.endswith(b"\r"):
            self._buffer += b"\n"
            events = self._lines()
        self._buffer.clear()
        self._data.clear()
        self._has_data = False
        return events

    def _lines(self) -> list[SseEvent]:
        events: list[SseEvent] = []
        start = 0
        while (bounds := _line_end(self._buffer, start)) is not None:
            end, start_next = bounds
            event = self._line(bytes(self._buffer[start:end]))
            start = start_next
            if event is not None:
                events.append(event)
        del self._buffer[:start]
        if len(self._buffer) > self._limit:
            raise MessageTooLargeError(f"an event stream line exceeds {self._limit} bytes")
        return events

    def _line(self, line: bytes) -> SseEvent | None:
        if not line:
            return self._dispatch()
        if line[0] == ord(":"):
            return None
        name, colon, value = line.partition(b":")
        if colon and value[:1] == b" ":
            value = value[1:]
        self._field(name, value)
        return None

    def _field(self, name: bytes, value: bytes) -> None:
        if name == b"data":
            if self._has_data:
                self._data.append(_LF)
            self._data += value
            self._has_data = True
            if len(self._data) > self._limit:
                raise MessageTooLargeError(f"an event's data exceeds {self._limit} bytes")
        elif name == b"event":
            self._event = value.decode("utf-8", errors="replace")
        elif name == b"id" and b"\x00" not in value:
            self._id = value.decode("utf-8", errors="replace")
        # retry and unknown fields are ignored: this decoder never reconnects.

    def _dispatch(self) -> SseEvent | None:
        has_data, data, event = self._has_data, bytes(self._data), self._event or DEFAULT_EVENT
        self._data.clear()
        self._has_data = False
        self._event = ""
        if not has_data:
            # Nothing to dispatch, for example a resumption priming event that only sets an id.
            return None
        return SseEvent(data, event, self._id)


def encode_event(data: bytes, event: str = DEFAULT_EVENT) -> bytes:
    """One event carrying ``data``: an ``event`` line, one ``data`` line per LF-separated
    line of ``data``, and the blank line. Decoding it yields ``data`` exactly.

    A CR cannot be carried: a reader would take it for a line break. JSON-RPC
    messages never contain one outside strings, where it is escaped.
    """
    if b"\r" in data:
        raise FramingError("an event's data must not contain a carriage return")
    lines = [b"event: " + event.encode("utf-8")]
    lines.extend(b"data: " + line for line in data.split(b"\n"))
    return b"\n".join(lines) + b"\n\n"
