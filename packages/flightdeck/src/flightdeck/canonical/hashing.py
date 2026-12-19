"""Hashing. sha256 for content addressing and chains, blake2b for seeds (seeds.py)."""

from __future__ import annotations

import hashlib
import hmac

from flightdeck.canonical.json import canonical
from flightdeck_core.types import Channel


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def hmac_sha256_hex(key: bytes, data: bytes) -> str:
    """Keyed sha256 as hex. Used where a digest must not be reproducible without the key."""
    return hmac.digest(key, data, "sha256").hex()


def hash_value(value: object) -> str:
    """sha256 hex of the canonical JSON of ``value``."""
    return sha256_hex(canonical(value))


def request_key(channel: Channel, normalised: object) -> str:
    """sha256(channel || 0x00 || canonical(normalised)), as hex.

    ``normalised`` must already have the channel's declared normalisation rules
    applied; this function does no normalisation itself.
    """
    return sha256_hex(channel.value.encode("ascii") + b"\x00" + canonical(normalised))
