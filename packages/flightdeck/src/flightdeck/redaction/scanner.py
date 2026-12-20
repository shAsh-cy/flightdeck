"""Secret scanner for cassettes, site data and results.

Uses the same redact-v1 rules as the redactor (``SecretMatcher``), so anything
the scanner reports is something redaction should have removed. Placeholders
and hashes are never findings (see ``flightdeck.redaction.fixtures`` for the
known-secret and benign fixtures and how each benign case is handled).

What is scanned:

- Directories recursively, in sorted order, without following symlinks. Files
  with a JSON or text suffix are scanned, and so are files without a suffix
  (cassette blobs live in ``<corpus>/blobs/<sha256>``).
- ``.jsonl`` files line by line; other files as a whole.
- A payload that decodes as JSON is scanned value by value (object keys and
  string values), exactly as the redactor walks it. Cassette bodies are
  unwrapped first: a ``{"size", "text"}`` body is scanned as the payload it
  holds, and a ``{"size", "b64"}`` body is base64-decoded and scanned, so
  encoded bytes never hide a secret and never produce noise.
- Anything else is scanned as text (UTF-8, or Latin-1 when not valid UTF-8).
- A payload that is an event stream (a streamed chat completion) is also scanned
  run by run: the text each delta field makes up across events, joined, so a secret
  split between two chunks is reported (pointer ``<body>/stream/<run>``) even though
  no line holds it whole.

Findings report the rule, the file, the line (None for a whole JSON document)
and a JSON pointer to the string, never the secret itself.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Final

import msgspec

from flightdeck.contracts.config import RedactionConfig
from flightdeck.contracts.errors import InputLimitError
from flightdeck.redaction.matcher import SecretMatcher, decode_text
from flightdeck_core.chatstream import parse_stream, text_runs

__all__ = ["MAX_SCAN_BYTES", "SCANNED_SUFFIXES", "Finding", "Scanner", "scan_paths"]

MAX_SCAN_BYTES: Final[int] = 64 * 1024 * 1024
SCANNED_SUFFIXES: Final[frozenset[str]] = frozenset(
    {"", ".json", ".jsonl", ".txt", ".md", ".log", ".csv", ".toml", ".yaml", ".yml", ".html"}
)
_DECODER: Final = msgspec.json.Decoder()
_STREAM_STARTS: Final = (b"data:", b":")


class Finding(msgspec.Struct, frozen=True, kw_only=True):
    """One secret found on disk. Carries where it is, never what it is."""

    path: str
    rule: str
    line: int | None = None
    pointer: str = ""
    """JSON pointer to the string that holds the secret; empty for plain text."""


def scan_paths(paths: Iterable[Path], matcher: SecretMatcher | None = None) -> list[Finding]:
    """Scan files and directories with the redact-v1 rules (default entropy settings)."""
    return Scanner(matcher or SecretMatcher.from_config(RedactionConfig())).scan(paths)


class Scanner:
    __slots__ = ("_matcher",)

    def __init__(self, matcher: SecretMatcher) -> None:
        self._matcher = matcher

    def scan(self, paths: Iterable[Path]) -> list[Finding]:
        return [finding for file in _files(paths) for finding in self.scan_file(file)]

    def scan_file(self, path: Path) -> list[Finding]:
        if path.stat().st_size > MAX_SCAN_BYTES:
            raise InputLimitError(f"{path} is larger than {MAX_SCAN_BYTES} bytes; not scanned")
        data = path.read_bytes()
        if path.suffix != ".jsonl":
            return self._payload(str(path), data, None, "")
        return [
            finding
            for number, line in enumerate(data.split(b"\n"), start=1)
            if line.strip()
            for finding in self._payload(str(path), line, number, "")
        ]

    def _payload(self, path: str, data: bytes, line: int | None, pointer: str) -> list[Finding]:
        try:
            value = _DECODER.decode(data)
        except (msgspec.DecodeError, RecursionError):
            text = decode_text(data)[0]
            return self._text(path, text, line, pointer) + self._runs(path, data, text, line, pointer)
        findings: list[Finding] = []
        for at, item in _strings(value, pointer):
            if isinstance(item, bytes):
                findings.extend(self._payload(path, item, line, at))
            else:
                findings.extend(self._text(path, item, line, at))
        return findings

    def _runs(self, path: str, data: bytes, text: str, line: int | None, pointer: str) -> list[Finding]:
        """Secrets in the joined runs of an event stream that the text scan cannot see."""
        if not data.lstrip().startswith(_STREAM_STARTS):
            return []
        findings: list[Finding] = []
        for key, fragments in text_runs(parse_stream(data)).items():
            joined = "".join(fragment.text for fragment in fragments)
            at = f"{pointer}/stream/" + "/".join(str(part) for part in key)
            findings.extend(
                Finding(path=path, rule=m.rule, line=line, pointer=at)
                for m in self._matcher.find(joined)
                if joined[m.start : m.end] not in text
            )
        return findings

    def _text(self, path: str, text: str, line: int | None, pointer: str) -> list[Finding]:
        return [
            Finding(path=path, rule=m.rule, line=_line_of(text, m.start, line, pointer), pointer=pointer)
            for m in self._matcher.find(text)
        ]


def _line_of(text: str, offset: int, line: int | None, pointer: str) -> int | None:
    """The 1-based line of ``offset``: within the file for plain text, the line the
    record is on for JSON lines, and None inside a whole JSON document."""
    if line is not None or pointer:
        return line
    return text.count("\n", 0, offset) + 1


def _files(paths: Iterable[Path]) -> Iterator[Path]:
    for path in paths:
        if path.is_symlink():
            continue
        if path.is_dir():
            yield from (
                p
                for p in sorted(path.rglob("*"))
                if p.is_file() and not p.is_symlink() and p.suffix in SCANNED_SUFFIXES
            )
        elif path.is_file():
            yield path


def _strings(value: object, root: str) -> Iterator[tuple[str, str | bytes]]:
    """(pointer, string) for every key and string value; bytes for cassette bodies,
    which the caller scans as nested payloads. Iterative, so depth is not limited
    by the Python stack."""
    stack: list[tuple[str, object]] = [(root, value)]
    while stack:
        pointer, item = stack.pop()
        if isinstance(item, str):
            yield pointer, item
        elif isinstance(item, list):
            stack.extend((f"{pointer}/{i}", child) for i, child in reversed(list(enumerate(item))))
        elif isinstance(item, dict):
            body = _body_payload(item, pointer)
            if body is not None:
                yield body
                continue
            for key, child in reversed(item.items()):
                at = f"{pointer}/{_escape(key)}"
                yield at, key
                stack.append((at, child))


def _body_payload(item: dict[str, object], pointer: str) -> tuple[str, bytes] | None:
    """The payload of a cassette Body ({"size": n, "text" | "b64": ...})."""
    if not isinstance(item.get("size"), int):
        return None
    text, b64 = item.get("text"), item.get("b64")
    if isinstance(text, str):
        return f"{pointer}/text", text.encode("utf-8", "surrogatepass")
    if isinstance(b64, str):
        try:
            return f"{pointer}/b64", base64.b64decode(b64, validate=True)
        except binascii.Error:
            return None
    return None


def _escape(key: str) -> str:
    return key.replace("~", "~0").replace("/", "~1")
