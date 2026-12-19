"""Read cassette directories with the contract structs.

The cassette package is built in parallel, so the report reads the on-disk
format directly (flightdeck.contracts.cassette) instead of importing it.
"""

from __future__ import annotations

import base64
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import msgspec

from flightdeck.contracts.cassette import Body, Manifest, StepRecord
from flightdeck.report.errors import ReportError

MANIFEST: Final[str] = "manifest.json"
FRAMES: Final[str] = "frames.jsonl"
CORPUS_DEPTH: Final[int] = 4
"""A cassette lives at <corpus>/<subject>/<task>/<fault_plan>/s<seed>-t<trial>/."""

_MANIFEST_DECODER: Final = msgspec.json.Decoder(Manifest)
_STEP_DECODER: Final = msgspec.json.Decoder(StepRecord)

type BlobLoader = Callable[[str], bytes]


class CassetteReadError(ReportError):
    """A cassette directory is missing a file or holds a record that does not decode."""


@dataclass(frozen=True, slots=True)
class Cassette:
    path: Path
    manifest: Manifest
    steps: tuple[StepRecord, ...]
    blobs: BlobLoader


def read_manifest(directory: Path) -> Manifest:
    path = directory / MANIFEST
    try:
        return _MANIFEST_DECODER.decode(path.read_bytes())
    except FileNotFoundError as exc:
        raise CassetteReadError(f"{path} does not exist") from exc
    except msgspec.DecodeError as exc:
        raise CassetteReadError(f"{path}: {exc}") from exc


def read_steps(directory: Path) -> tuple[StepRecord, ...]:
    path = directory / FRAMES
    try:
        lines = path.read_bytes().splitlines()
    except FileNotFoundError as exc:
        raise CassetteReadError(f"{path} does not exist") from exc
    records = []
    for lineno, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            records.append(_STEP_DECODER.decode(line))
        except msgspec.DecodeError as exc:
            raise CassetteReadError(f"{path}:{lineno}: {exc}") from exc
    return tuple(sorted(records, key=lambda record: record.step))


def corpus_blob_loader(directory: Path) -> BlobLoader:
    """Blobs are shared per corpus, four directories above the cassette."""
    blobs = directory.parents[CORPUS_DEPTH - 1] / "blobs"

    def load(digest: str) -> bytes:
        path = blobs / digest
        try:
            return path.read_bytes()
        except FileNotFoundError as exc:
            raise CassetteReadError(f"blob {digest} is missing under {blobs}") from exc

    return load


def read_cassette(directory: Path) -> Cassette:
    return Cassette(
        path=directory,
        manifest=read_manifest(directory),
        steps=read_steps(directory),
        blobs=corpus_blob_loader(directory),
    )


def body_bytes(body: Body, blobs: BlobLoader) -> bytes:
    if body.text is not None:
        return body.text.encode("utf-8")
    if body.b64 is not None:
        return base64.b64decode(body.b64)
    if body.blob is not None:
        return blobs(body.blob)
    return b""


def body_text(body: Body, blobs: BlobLoader) -> str:
    """The body as text; bytes that are not UTF-8 are replaced, since this is for display."""
    if body.text is not None:
        return body.text
    return body_bytes(body, blobs).decode("utf-8", errors="replace")


def cassette_dirs(root: Path) -> Iterator[Path]:
    """Every cassette directory under ``root``, in sorted path order."""
    for manifest in sorted(root.rglob(MANIFEST)):
        yield manifest.parent
