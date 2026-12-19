"""Redaction before any write, and the cassette secret scanner."""

from __future__ import annotations

from flightdeck.redaction.errors import RedactionError, SaltFileError
from flightdeck.redaction.matcher import SecretMatch, SecretMatcher
from flightdeck.redaction.redactor import Redactor
from flightdeck.redaction.rules import RULESET_ID
from flightdeck.redaction.salt import SaltStore
from flightdeck.redaction.scanner import Finding, scan_paths

__all__ = [
    "RULESET_ID",
    "Finding",
    "RedactionError",
    "Redactor",
    "SaltFileError",
    "SaltStore",
    "SecretMatch",
    "SecretMatcher",
    "scan_paths",
]
