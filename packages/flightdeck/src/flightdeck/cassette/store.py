"""Filesystem cassette store: the directory layout in flightdeck.contracts.cassette.

    <root>/<corpus>/<subject>/<task>/<fault_plan>/s<seed>-t<trial>/
        manifest.json   canonical JSON of Manifest
        frames.jsonl    one canonical JSON StepRecord per line, in step order
    <root>/<corpus>/blobs/<sha256>

Every file is written atomically (temporary file plus rename): frames and blobs
first, the manifest last, so a cassette with a manifest is complete. Reading
treats the files as untrusted input (see flightdeck.cassette.files).
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Final

import msgspec

from flightdeck.canonical.hashing import sha256_hex
from flightdeck.canonical.json import canonical
from flightdeck.cassette.files import (
    MAX_FRAMES_BYTES,
    MAX_LINE_BYTES,
    atomic_write,
    check_depth,
    confine,
    read_limited,
    safe_component,
)
from flightdeck.cassette.keys import key_for
from flightdeck.cassette.records import (
    BlobSaver,
    frame_from_message,
    manifest_seal,
    message_from_frame,
    record_hash,
    seal,
    sealed_manifest,
)
from flightdeck.cassette.spool import read_spool
from flightdeck.contracts.cassette import GENESIS_HASH, Manifest, StepRecord
from flightdeck.contracts.errors import CassetteError, InputLimitError
from flightdeck.contracts.ports import CassetteRef, ManifestBuilder, StepDraft
from flightdeck_core.types import Channel, Direction, Frame

__all__ = [
    "BLOBS_DIR",
    "FRAMES_FILE",
    "MANIFEST_FILE",
    "MAX_MANIFEST_BYTES",
    "BlobStore",
    "FilesystemCassetteStore",
    "FilesystemTrajectoryReader",
    "FilesystemTrajectoryWriter",
]

MANIFEST_FILE: Final[str] = "manifest.json"
FRAMES_FILE: Final[str] = "frames.jsonl"
BLOBS_DIR: Final[str] = "blobs"
MAX_MANIFEST_BYTES: Final[int] = 1024 * 1024
_DIGEST: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{64}")
_TRIAL_DIR: Final[re.Pattern[str]] = re.compile(r"s(-?[0-9]+)-t(-?[0-9]+)")
_RECORD_DECODER: Final = msgspec.json.Decoder(StepRecord)
_MANIFEST_DECODER: Final = msgspec.json.Decoder(Manifest)

type IndexKey = tuple[Channel, str, int]


class BlobStore:
    """Content-addressed bodies shared by every cassette in a corpus."""

    __slots__ = ("_directory",)

    def __init__(self, directory: Path) -> None:
        self._directory = directory

    def put(self, data: bytes) -> str:
        """Store ``data`` once and return its sha256 hex."""
        digest = sha256_hex(data)
        path = self._path(digest)
        if not (path.is_file() and path.stat().st_size == len(data)):
            self._directory.mkdir(parents=True, exist_ok=True)
            atomic_write(path, data)
        return digest

    def get(self, digest: str) -> bytes:
        """The payload stored under ``digest``. Raises CassetteError if it was altered."""
        path = self._path(digest)
        if not path.exists():
            raise CassetteError(f"blob {digest} is missing")
        data = read_limited(path, MAX_FRAMES_BYTES)
        if sha256_hex(data) != digest:
            raise CassetteError(f"blob {digest} does not match its hash")
        return data

    def digests(self) -> list[str]:
        if not self._directory.is_dir():
            return []
        return sorted(p.name for p in self._directory.iterdir() if _DIGEST.fullmatch(p.name))

    def remove(self, digest: str) -> None:
        self._path(digest).unlink()

    def _path(self, digest: str) -> Path:
        if not _DIGEST.fullmatch(digest):
            raise InputLimitError(f"{digest!r} is not a sha256 blob reference")
        return self._directory / digest


class FilesystemTrajectoryWriter:
    """Buffers drafts in any order; on finish orders, chains and writes them."""

    __slots__ = ("_blobs", "_directory", "_drafts", "_finished", "_root")

    def __init__(self, directory: Path, blobs: BlobStore, root: Path) -> None:
        self._directory = confine(root, directory)
        self._blobs = blobs
        self._root = root
        self._drafts: dict[int, StepDraft] = {}
        self._finished = False

    def append(self, draft: StepDraft) -> None:
        if self._finished:
            raise CassetteError("the trajectory was already written")
        if draft.step in self._drafts:
            raise CassetteError(f"step {draft.step} was recorded twice")
        self._drafts[draft.step] = draft

    def add_spool(self, path: Path) -> None:
        for draft in read_spool(path):
            self.append(draft)

    def finish(self, build_manifest: ManifestBuilder) -> Path:
        if self._finished:
            raise CassetteError("the trajectory was already written")
        records = self._chain(self._ordered())
        _index(records)
        trajectory_hash = records[-1].hash if records else GENESIS_HASH
        manifest = build_manifest(trajectory_hash, len(records))
        if manifest.trajectory_hash != trajectory_hash or manifest.steps != len(records):
            raise CassetteError("the manifest does not describe the recorded trajectory")
        frames = b"".join(canonical(record) + b"\n" for record in records)
        if len(frames) > MAX_FRAMES_BYTES:
            raise CassetteError(f"{FRAMES_FILE} would be larger than {MAX_FRAMES_BYTES} bytes")
        self._directory.mkdir(parents=True, exist_ok=True)
        confine(self._root, self._directory)
        # A cassette with a manifest is complete. When one is rewritten, the old manifest
        # goes first, so a crash between the two writes leaves an incomplete cassette
        # (ignored) rather than new frames under the old manifest.
        (self._directory / MANIFEST_FILE).unlink(missing_ok=True)
        atomic_write(self._directory / FRAMES_FILE, frames)
        atomic_write(self._directory / MANIFEST_FILE, canonical(sealed_manifest(manifest)))
        self._finished = True
        return self._directory

    def _ordered(self) -> list[StepDraft]:
        steps = sorted(self._drafts)
        if steps != list(range(len(steps))):
            missing = sorted(set(range(max(steps) + 1)) - set(steps))
            raise CassetteError(f"steps are not contiguous from 0; missing {missing[:10]}")
        return [self._drafts[step] for step in steps]

    def _chain(self, drafts: Sequence[StepDraft]) -> list[StepRecord]:
        records: list[StepRecord] = []
        prev = GENESIS_HASH
        for draft in drafts:
            record = seal(_unsealed(draft, prev, self._blobs.put))
            if len(canonical(record)) > MAX_LINE_BYTES:
                raise CassetteError(f"step {draft.step} is larger than {MAX_LINE_BYTES} bytes")
            records.append(record)
            prev = record.hash
        return records


def _unsealed(draft: StepDraft, prev: str, save_blob: BlobSaver) -> StepRecord:
    return StepRecord(
        step=draft.step,
        channel=draft.channel,
        era=draft.era,
        key=draft.key,
        occurrence=draft.occurrence,
        vt_ms=draft.vt_ms,
        request=message_from_frame(draft.request, save_blob),
        response=None if draft.response is None else message_from_frame(draft.response, save_blob),
        faults=draft.faults,
        prev=prev,
        hash="",
    )


class FilesystemTrajectoryReader:
    """One recorded trajectory, loaded and indexed for exact lookup.

    Structural problems (oversized or malformed files) raise on construction.
    Integrity problems (a changed record, a broken ``prev`` link, a manifest that
    names another trajectory) make ``verify_chain`` return False.
    """

    __slots__ = ("_blobs", "_chain_ok", "_index", "_manifest", "_records", "_verified")

    def __init__(self, directory: Path, blobs: BlobStore) -> None:
        self._blobs = blobs
        self._manifest = _load_manifest(directory / MANIFEST_FILE)
        lines = _load_lines(directory / FRAMES_FILE)
        self._records = tuple(_decode_record(line, number) for number, line in enumerate(lines, start=1))
        self._chain_ok = _chain_intact(lines, self._records, self._manifest)
        self._index = _index(self._records)
        self._verified: set[int] = set()

    @property
    def manifest(self) -> Manifest:
        return self._manifest

    def steps(self) -> Sequence[StepRecord]:
        return self._records

    def verify_chain(self) -> bool:
        return self._chain_ok

    def lookup(self, channel: Channel, key: str, occurrence: int) -> StepRecord | None:
        """Exact match on (channel, key, occurrence).

        A hit is checked once against its recorded request: if the recorded
        request does not produce the recorded key (an edited cassette), this
        raises CassetteError rather than serve the response (I1).
        """
        record = self._index.get((channel, key, occurrence))
        if record is not None and record.key and record.step not in self._verified:
            if key_for(channel, self.request_frame(record)) != record.key:
                raise CassetteError(f"step {record.step}: the recorded request does not match its key")
            self._verified.add(record.step)
        return record

    def request_frame(self, record: StepRecord) -> Frame:
        return frame_from_message(record.channel, Direction.TO_UPSTREAM, record.request, (), self._blobs.get)

    def response_frame(self, record: StepRecord) -> Frame | None:
        if record.response is None:
            return None
        return frame_from_message(
            record.channel, Direction.TO_CLIENT, record.response, record.faults, self._blobs.get
        )

    def blob_digests(self) -> set[str]:
        """Every blob this trajectory references."""
        messages = [m for r in self._records for m in (r.request, r.response) if m is not None]
        return {m.body.blob for m in messages if m.body.blob is not None}


class FilesystemCassetteStore:
    """CassetteStore over a directory tree rooted at ``root``."""

    __slots__ = ("_root",)

    def __init__(self, root: Path) -> None:
        self._root = root

    def writer(self, ref: CassetteRef) -> FilesystemTrajectoryWriter:
        return FilesystemTrajectoryWriter(self._directory(ref), self._blobs(ref.corpus), self._root)

    def reader(self, ref: CassetteRef) -> FilesystemTrajectoryReader:
        directory = self._directory(ref)
        if not (directory / MANIFEST_FILE).is_file():
            raise CassetteError(f"no cassette at {ref.corpus}/{ref.path()}")
        return FilesystemTrajectoryReader(confine(self._root, directory), self._blobs(ref.corpus))

    def exists(self, ref: CassetteRef) -> bool:
        return (self._directory(ref) / MANIFEST_FILE).is_file()

    def refs(self, corpus: str) -> Iterator[CassetteRef]:
        """Every complete cassette in ``corpus``, in path order."""
        corpus_dir = self._root / safe_component(corpus)
        for manifest in sorted(corpus_dir.glob(f"*/*/*/*/{MANIFEST_FILE}")):
            subject, task, fault_plan, trial_dir, _ = manifest.relative_to(corpus_dir).parts
            match = _TRIAL_DIR.fullmatch(trial_dir)
            if match is None or subject == BLOBS_DIR:
                continue
            confine(self._root, manifest)
            seed, trial = int(match.group(1)), int(match.group(2))
            yield CassetteRef(
                corpus=corpus, subject=subject, task=task, fault_plan=fault_plan, seed=seed, trial=trial
            )

    def gc(self, corpus: str) -> int:
        """Delete blobs no cassette in ``corpus`` references. Returns how many.

        Reads every cassette first and deletes nothing if any is unreadable. Run
        it when no writer is recording into the corpus: a writer stores its
        blobs before its manifest, and gc cannot see a cassette without one.
        """
        referenced: set[str] = set()
        for ref in self.refs(corpus):
            referenced |= self.reader(ref).blob_digests()
        blobs = self._blobs(corpus)
        unreferenced = [digest for digest in blobs.digests() if digest not in referenced]
        for digest in unreferenced:
            blobs.remove(digest)
        return len(unreferenced)

    def _directory(self, ref: CassetteRef) -> Path:
        for component in (ref.corpus, ref.subject, ref.task, ref.fault_plan):
            safe_component(component)
        if ref.subject == BLOBS_DIR:
            raise InputLimitError(f"{BLOBS_DIR!r} is reserved and cannot be a subject name")
        return confine(self._root, self._root / ref.corpus / ref.path())

    def _blobs(self, corpus: str) -> BlobStore:
        return BlobStore(confine(self._root, self._root / safe_component(corpus) / BLOBS_DIR))


def _load_manifest(path: Path) -> Manifest:
    data = read_limited(path, MAX_MANIFEST_BYTES)
    check_depth(data)
    try:
        return _MANIFEST_DECODER.decode(data)
    except msgspec.DecodeError as exc:
        raise CassetteError(f"{path} is not a valid manifest: {exc}") from exc


def _load_lines(path: Path) -> list[bytes]:
    if not path.exists():
        raise CassetteError(f"{path} is missing")
    data = read_limited(path, MAX_FRAMES_BYTES)
    if data and not data.endswith(b"\n"):
        raise CassetteError(f"{path} does not end with a newline; it may be truncated")
    lines = data.split(b"\n")[:-1] if data else []
    for number, line in enumerate(lines, start=1):
        if len(line) > MAX_LINE_BYTES:
            raise InputLimitError(f"{path}:{number} is longer than {MAX_LINE_BYTES} bytes")
        check_depth(line)
    return lines


def _decode_record(line: bytes, number: int) -> StepRecord:
    try:
        return _RECORD_DECODER.decode(line)
    except msgspec.DecodeError as exc:
        raise CassetteError(f"{FRAMES_FILE}:{number} is not a step record: {exc}") from exc


def _chain_intact(lines: Sequence[bytes], records: Sequence[StepRecord], manifest: Manifest) -> bool:
    """Every line canonical, every hash recomputed, every prev linked, steps 0..n-1,
    and the manifest naming the last hash. Canonical lines also rule out unknown
    members, which the typed decoder would otherwise drop silently."""
    prev = GENESIS_HASH
    for index, (line, record) in enumerate(zip(lines, records, strict=True)):
        intact = (
            record.step == index
            and record.prev == prev
            and canonical(record) == line
            and record_hash(record) == record.hash
        )
        if not intact:
            return False
        prev = record.hash
    return (
        manifest.trajectory_hash == prev
        and manifest.steps == len(records)
        and manifest.seal == manifest_seal(manifest)
    )


def _index(records: Sequence[StepRecord]) -> dict[IndexKey, StepRecord]:
    index: dict[IndexKey, StepRecord] = {}
    for record in records:
        coordinates = (record.channel, record.key, record.occurrence)
        if coordinates in index:
            raise CassetteError(
                f"step {record.step} repeats the coordinates of step {index[coordinates].step}"
            )
        index[coordinates] = record
    return index
