"""Redaction of streamed model responses (text/event-stream of chat completion chunks).

A streamed response spreads its content and each tool call's arguments over many
events, so a secret can be split between two chunks where no single string holds
it. The stream is redacted in two passes:

1. Each event on its own: the chunk's keys and strings as for a JSON body, any line
   that is not a data line, and data that is not JSON, as text.
2. Each run (the text one delta field makes up across events, see
   flightdeck_core.chatstream.text_runs) joined: every secret found in the joined
   text is replaced by its placeholder in the fragment where it starts, and its
   remaining characters are removed from the fragments after it.

Only the events that changed are re-encoded; the others keep their bytes.
"""

from __future__ import annotations

from collections.abc import Callable

from flightdeck.redaction.matcher import SecretMatch, decode_text
from flightdeck_core.chatstream import Fragment, StreamEvent, encode_stream, parse_stream, text_runs

__all__ = ["StreamRedaction"]

type TextRedaction = Callable[[str], str]
type TreeRedaction = Callable[[list[object]], bool]
type Finder = Callable[[str], list[SecretMatch]]
type Placeholder = Callable[[str], str]


def _spliced(
    joined: str, lengths: list[int], matches: list[SecretMatch], placeholder: Placeholder
) -> list[str]:
    """The fragments' new texts: each match's placeholder in the fragment where it starts."""
    texts: list[str] = []
    offset = 0
    for length in lengths:
        end = offset + length
        parts: list[str] = []
        cursor = offset
        for match in matches:
            if match.end <= offset or match.start >= end:
                continue
            if match.start > cursor:
                parts.append(joined[cursor : match.start])
            if match.start >= offset:
                parts.append(placeholder(joined[match.start : match.end]))
            cursor = max(cursor, min(match.end, end))
        parts.append(joined[cursor:end])
        texts.append("".join(parts))
        offset = end
    return texts


class StreamRedaction:
    """The two passes above, over the redactor's own text and tree functions."""

    __slots__ = ("_find", "_placeholder", "_text", "_tree")

    def __init__(
        self, find: Finder, placeholder: Placeholder, text: TextRedaction, tree: TreeRedaction
    ) -> None:
        self._find = find
        self._placeholder = placeholder
        self._text = text
        self._tree = tree

    def redact(self, body: bytes) -> bytes:
        """Redacted stream bytes, or ``body`` itself when nothing matched."""
        events = parse_stream(body)
        changed = False
        for event in events:
            changed = self._event(event) or changed
        for fragments in text_runs(events).values():
            changed = self._run(fragments) or changed
        return encode_stream(events) if changed else body

    def _event(self, event: StreamEvent) -> bool:
        changed = False
        for position, line in enumerate(event.lines):
            if event.chunk is not None and line.startswith(b"data:"):
                continue
            text, encoding = decode_text(line)
            redacted = self._text(text)
            if redacted is not text:
                event.lines[position] = redacted.encode(encoding)
                changed = True
        if event.chunk is not None:
            changed = self._tree([event.chunk]) or changed
        if changed:
            event.edited = True
        return changed

    def _run(self, fragments: list[Fragment]) -> bool:
        texts = [fragment.text for fragment in fragments]
        joined = "".join(texts)
        matches = self._find(joined)
        if not matches:
            return False
        lengths = [len(text) for text in texts]
        for fragment, text in zip(
            fragments, _spliced(joined, lengths, matches, self._placeholder), strict=True
        ):
            fragment.replace(text)
        return True
