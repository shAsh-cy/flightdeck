"""Finds secrets in text with the redact-v1 rules. Shared by the redactor and the scanner."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from flightdeck.contracts.config import RedactionConfig
from flightdeck.redaction.rules import (
    ENTROPY_RULE_NAME,
    EXEMPT_HEX_LENGTHS,
    HEX_PATTERN,
    IDENTIFIER_WORD_PATTERN,
    KNOWN_FORMATS,
    PATH_SEGMENT_PATTERN,
    TOKEN_CHARS,
    UUID_PATTERN,
    SecretRule,
)

__all__ = ["SecretMatch", "SecretMatcher", "decode_text", "shannon_entropy"]

_COMPILED: Final[tuple[tuple[SecretRule, re.Pattern[str]], ...]] = tuple(
    (rule, re.compile(rule.pattern, re.IGNORECASE if rule.ignore_case else 0)) for rule in KNOWN_FORMATS
)
_IDENTIFIER_SEPARATORS: Final[re.Pattern[str]] = re.compile(r"[_-]+")
_MASK: Final[str] = "\x00"
"""Stands in for an already matched secret while looking for entropy tokens, so
offsets are kept and a token never spans a known secret. Not a token character."""


@dataclass(frozen=True, slots=True)
class SecretMatch:
    """One secret in a text: the rule that found it and its span."""

    rule: str
    start: int
    end: int


def decode_text(data: bytes) -> tuple[str, str]:
    """``data`` as text, and the codec that maps that text back to the same bytes.

    UTF-8 when valid; Latin-1 otherwise, which maps every byte to one character
    and back, so bytes outside any secret are kept exactly.
    """
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("latin-1"), "latin-1"


def shannon_entropy(token: str) -> float:
    """Shannon entropy of ``token`` in bits per character."""
    if not token:
        return 0.0
    length = len(token)
    return -sum(n / length * math.log2(n / length) for n in Counter(token).values())


def _is_exempt(token: str) -> bool:
    """Hashes and ids look random but are not secrets (see rules.py)."""
    if len(token) in EXEMPT_HEX_LENGTHS and HEX_PATTERN.fullmatch(token):
        return True
    return UUID_PATTERN.fullmatch(token) is not None


def _splice(text: str, matches: list[SecretMatch], substitute: Callable[[str], str]) -> str:
    """``text`` with each matched span replaced by ``substitute(span text)``."""
    parts: list[str] = []
    cursor = 0
    for match in matches:
        parts.append(text[cursor : match.start])
        parts.append(substitute(text[match.start : match.end]))
        cursor = match.end
    parts.append(text[cursor:])
    return "".join(parts)


def _mask(secret: str) -> str:
    return _MASK * len(secret)


class SecretMatcher:
    """Compiled redact-v1 rules for one entropy setting.

    Known formats are matched first; entropy tokens are then looked for in what
    is left, so the two never overlap and replacing every match once leaves
    nothing for a second pass to find (redaction is idempotent).
    """

    __slots__ = ("_min_length", "_threshold", "_tokens")

    def __init__(self, *, entropy_threshold: float, min_token_length: int) -> None:
        if min_token_length < 1 or entropy_threshold <= 0:
            raise ValueError("min_token_length must be >= 1 and entropy_threshold > 0")
        self._threshold = entropy_threshold
        self._min_length = min_token_length
        # ASCII: the class is ASCII already, and the flag lets the engine skip
        # Unicode case tables, which is measurably faster on long bodies.
        self._tokens = re.compile(f"[{TOKEN_CHARS}]{{{min_token_length},}}", re.ASCII)

    @classmethod
    def from_config(cls, config: RedactionConfig) -> SecretMatcher:
        return cls(entropy_threshold=config.entropy_threshold, min_token_length=config.min_token_length)

    def find(self, text: str) -> list[SecretMatch]:
        """Every secret in ``text``, ordered by position, never overlapping."""
        known = _known_secrets(text)
        masked = _splice(text, known, _mask) if known else text
        tokens = [
            SecretMatch(ENTROPY_RULE_NAME, m.start(), m.end())
            for m in self._tokens.finditer(masked)
            if self._is_high_entropy(m.group())
        ]
        return sorted(known + tokens, key=lambda match: match.start)

    def replace(self, text: str, placeholder: Callable[[str], str]) -> str:
        """``text`` with every secret replaced by ``placeholder(secret)``.

        Returns the same string object when nothing matched.
        """
        matches = self.find(text)
        return _splice(text, matches, placeholder) if matches else text

    def _is_high_entropy(self, token: str) -> bool:
        if "/" in token:
            segments = token.split("/")
            if all(PATH_SEGMENT_PATTERN.fullmatch(segment) for segment in segments):
                return any(self._is_random(segment) for segment in segments)
        elif "_" in token or "-" in token:
            words = [word for word in _IDENTIFIER_SEPARATORS.split(token) if word]
            if words and all(IDENTIFIER_WORD_PATTERN.fullmatch(word) for word in words):
                return any(self._is_random(word) for word in words)
        return self._is_random(token)

    def _is_random(self, token: str) -> bool:
        return (
            len(token) >= self._min_length
            and not _is_exempt(token)
            and shannon_entropy(token) >= self._threshold
        )


def _known_secrets(text: str) -> list[SecretMatch]:
    """Matches of every known format, overlapping ones merged, ordered by position."""
    lowered: str | None = None
    found: list[SecretMatch] = []
    for rule, pattern in _COMPILED:
        probe = text
        if rule.ignore_case:
            lowered = text.lower() if lowered is None else lowered
            probe = lowered
        if any(anchor in probe for anchor in rule.anchors):
            found.extend(_secret_span(rule, match) for match in pattern.finditer(text))
    return _merge(found)


def _secret_span(rule: SecretRule, match: re.Match[str]) -> SecretMatch:
    start, end = match.span(rule.secret_group or 0)
    return SecretMatch(rule.name, start, end)


def _merge(matches: list[SecretMatch]) -> list[SecretMatch]:
    """Union of overlapping spans, keeping the rule of the earliest one."""
    merged: list[SecretMatch] = []
    for match in sorted(matches, key=lambda m: (m.start, -m.end)):
        if merged and match.start < merged[-1].end:
            last = merged[-1]
            merged[-1] = SecretMatch(last.rule, last.start, max(last.end, match.end))
        else:
            merged.append(match)
    return merged
