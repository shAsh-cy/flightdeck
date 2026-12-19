"""Cassettes: normalisation rule sets, request keys, occurrence matching, hash chain,
store, modes and blob garbage collection."""

from __future__ import annotations

from flightdeck.cassette.keys import key_for, key_of
from flightdeck.cassette.normalise import NORMALISATION_RULES, normalise
from flightdeck.cassette.stages import (
    GATE_MODES,
    CassetteStages,
    RecordStage,
    ReplayStage,
    ReplayThenLiveStage,
    ReplayUpstream,
)
from flightdeck.cassette.store import FilesystemCassetteStore

__all__ = [
    "GATE_MODES",
    "NORMALISATION_RULES",
    "CassetteStages",
    "FilesystemCassetteStore",
    "RecordStage",
    "ReplayStage",
    "ReplayThenLiveStage",
    "ReplayUpstream",
    "key_for",
    "key_of",
    "normalise",
]
