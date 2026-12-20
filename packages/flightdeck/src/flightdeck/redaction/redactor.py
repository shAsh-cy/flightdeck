"""The redactor: replaces secrets in frames with deterministic placeholders.

Placeholder: ``<redacted:`` + the first 8 hex digits of HMAC-SHA256(salt, secret)
+ ``>``. JSON bodies are decoded once, string values and object keys are
redacted, and the body is re-encoded with msgspec (which keeps key order and
compact separators) only if something changed. Other bodies are redacted as
text. A response that is an event stream (a streamed chat completion) is redacted
event by event and across events (flightdeck.redaction.stream). A frame in which
nothing matched is returned as the same object.
"""

from __future__ import annotations

from typing import Final

import msgspec

from flightdeck.canonical.hashing import hmac_sha256_hex
from flightdeck.contracts.config import RedactionConfig
from flightdeck.redaction.errors import RedactionError
from flightdeck.redaction.matcher import SecretMatcher, decode_text
from flightdeck.redaction.rules import HEADER_DENY_LIST
from flightdeck.redaction.salt import MIN_SALT_BYTES
from flightdeck.redaction.stream import StreamRedaction
from flightdeck_core.chatstream import is_event_stream
from flightdeck_core.types import Frame, FrameKind, Header

__all__ = ["Redactor"]

_DECODER: Final = msgspec.json.Decoder()
_ENCODER: Final = msgspec.json.Encoder()
_PLACEHOLDER_HEX: Final[int] = 8


class Redactor:
    """Implements flightdeck_core.types.Redactor with the redact-v1 rules."""

    __slots__ = ("_matcher", "_salt", "_stream")

    def __init__(self, salt: bytes, matcher: SecretMatcher) -> None:
        if len(salt) < MIN_SALT_BYTES:
            raise RedactionError(f"redaction salt must have at least {MIN_SALT_BYTES} bytes")
        self._salt = salt
        self._matcher = matcher
        self._stream = StreamRedaction(
            matcher.find, self.placeholder, self.redact_text, self._redact_in_place
        )

    @classmethod
    def from_config(cls, config: RedactionConfig, salt: bytes) -> Redactor:
        return cls(salt, SecretMatcher.from_config(config))

    def placeholder(self, secret: str) -> str:
        digest = hmac_sha256_hex(self._salt, secret.encode("utf-8", "surrogatepass"))
        return f"<redacted:{digest[:_PLACEHOLDER_HEX]}>"

    def redact_text(self, text: str) -> str:
        """``text`` with every secret replaced. The same object when nothing matched."""
        return self._matcher.replace(text, self.placeholder)

    def redact_frame(self, frame: Frame) -> Frame:
        # Only responses are read as streams: a request is always redacted as a body,
        # so a client cannot opt out of JSON decoding by declaring a content type.
        if frame.kind is FrameKind.RESPONSE and is_event_stream(frame.headers):
            body = self._stream.redact(frame.body)
        else:
            body = self.redact_body(frame.body)
        headers = self._redact_headers(frame.headers)
        if body is frame.body and headers is frame.headers:
            return frame
        return msgspec.structs.replace(frame, body=body, headers=headers)

    def redact_body(self, body: bytes) -> bytes:
        """Redacted bytes, or ``body`` itself when nothing matched."""
        text, encoding = decode_text(body)
        if b"\\" not in body and not self._matcher.find(text):
            # Without escapes every JSON string appears verbatim between quotes,
            # so no match in the raw text means no match in any decoded string.
            return body
        try:
            holder = [_DECODER.decode(body)]
        except (msgspec.DecodeError, RecursionError):
            redacted = self.redact_text(text)
            return body if redacted is text else redacted.encode(encoding)
        if not self._redact_in_place(holder):
            return body
        return _ENCODER.encode(holder[0])

    def _redact_in_place(self, root: list[object]) -> bool:
        """Redact every key and string inside the freshly decoded ``root`` in place.

        Iterative, so nesting depth is limited by msgspec's decoder rather than
        the Python stack. Returns whether anything changed.
        """
        changed = False
        stack: list[object] = [root]
        while stack:
            item = stack.pop()
            if isinstance(item, list):
                changed = self._redact_list(item, stack) or changed
            elif isinstance(item, dict):
                changed = self._redact_object(item, stack) or changed
        return changed

    def _redact_list(self, items: list[object], stack: list[object]) -> bool:
        changed = False
        for index, item in enumerate(items):
            redacted = self._visit(item, stack)
            if redacted is not item:
                items[index] = redacted
                changed = True
        return changed

    def _redact_object(self, obj: dict[str, object], stack: list[object]) -> bool:
        pairs = [(self.redact_text(key), self._visit(value, stack)) for key, value in obj.items()]
        changed = any(k is not k0 or v is not v0 for (k, v), (k0, v0) in zip(pairs, obj.items(), strict=True))
        if changed:
            # Rebuilt in place so the parent keeps its reference and key order is kept.
            obj.clear()
            obj.update(pairs)
        return changed

    def _visit(self, item: object, stack: list[object]) -> object:
        """A redacted string, or the item itself after queueing containers."""
        if isinstance(item, str):
            return self.redact_text(item)
        if isinstance(item, list | dict):
            stack.append(item)
        return item

    def _redact_headers(self, headers: tuple[Header, ...]) -> tuple[Header, ...]:
        kept: list[Header] = []
        changed = False
        for name, value in headers:
            if name.lower() in HEADER_DENY_LIST:
                changed = True
                continue
            redacted = self.redact_text(value)
            changed = changed or redacted is not value
            kept.append((name, redacted))
        return tuple(kept) if changed else headers
