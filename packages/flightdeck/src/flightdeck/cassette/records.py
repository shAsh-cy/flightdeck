"""Conversions between frames and recorded messages, and step record hashing."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Callable

import msgspec

from flightdeck.canonical.hashing import hash_value, sha256_hex
from flightdeck.contracts.cassette import BLOB_THRESHOLD, Body, Manifest, Message, StepRecord
from flightdeck.contracts.errors import CassetteError
from flightdeck_core.types import Channel, Direction, Frame, InjectedFault

__all__ = [
    "BlobLoader",
    "BlobSaver",
    "body_bytes",
    "body_matches",
    "encode_body",
    "frame_from_message",
    "manifest_seal",
    "message_from_frame",
    "record_hash",
    "seal",
    "sealed_manifest",
]

type BlobSaver = Callable[[bytes], str]
"""Stores a payload and returns its sha256 hex."""
type BlobLoader = Callable[[str], bytes]
"""Returns the payload stored under a sha256 hex."""


def encode_body(data: bytes, save_blob: BlobSaver) -> Body:
    """Exact text when the bytes are UTF-8, base64 otherwise; a blob reference when
    the body is larger than BLOB_THRESHOLD."""
    if len(data) > BLOB_THRESHOLD:
        return Body(size=len(data), blob=save_blob(data))
    try:
        return Body(size=len(data), text=data.decode("utf-8"))
    except UnicodeDecodeError:
        return Body(size=len(data), b64=base64.b64encode(data).decode("ascii"))


def body_bytes(body: Body, load_blob: BlobLoader) -> bytes:
    """The recorded payload. Raises CassetteError if the body is malformed."""
    if body.text is not None:
        data = body.text.encode("utf-8")
    elif body.b64 is not None:
        try:
            data = base64.b64decode(body.b64, validate=True)
        except binascii.Error as exc:
            raise CassetteError("recorded body has invalid base64") from exc
    elif body.blob is not None:
        data = load_blob(body.blob)
    else:
        raise CassetteError("recorded body has neither text, b64 nor blob")
    if len(data) != body.size:
        raise CassetteError(f"recorded body is {len(data)} bytes but declares {body.size}")
    return data


def body_matches(body: Body, data: bytes) -> bool:
    """Whether ``data`` is exactly the recorded payload, without loading blobs."""
    if body.size != len(data):
        return False
    if body.blob is not None:
        return body.blob == sha256_hex(data)
    return body_bytes(body, _no_blobs) == data


def message_from_frame(frame: Frame, save_blob: BlobSaver) -> Message:
    return Message(
        kind=frame.kind,
        body=encode_body(frame.body, save_blob),
        method=frame.method,
        status=frame.status,
        headers=frame.headers,
    )


def frame_from_message(
    channel: Channel,
    direction: Direction,
    message: Message,
    faults: tuple[InjectedFault, ...],
    load_blob: BlobLoader,
) -> Frame:
    return Frame(
        channel=channel,
        direction=direction,
        kind=message.kind,
        body=body_bytes(message.body, load_blob),
        method=message.method,
        status=message.status,
        headers=message.headers,
        faults=faults,
    )


def record_hash(record: StepRecord) -> str:
    """sha256 of canonical JSON of the record without its ``hash`` member."""
    fields = msgspec.to_builtins(record)
    del fields["hash"]
    return hash_value(fields)


def seal(record: StepRecord) -> StepRecord:
    """``record`` with ``hash`` set from its other fields (``prev`` included)."""
    return msgspec.structs.replace(record, hash=record_hash(record))


def manifest_seal(manifest: Manifest) -> str:
    """sha256 of canonical JSON of the manifest without its ``seal`` member."""
    fields = msgspec.to_builtins(manifest)
    fields.pop("seal", None)
    return hash_value(fields)


def sealed_manifest(manifest: Manifest) -> Manifest:
    return msgspec.structs.replace(manifest, seal=manifest_seal(manifest))


def _no_blobs(digest: str) -> bytes:  # pragma: no cover - callers check blob first
    raise CassetteError(f"blob {digest} was not expected here")
