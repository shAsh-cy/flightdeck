"""Rule set redact-v1, declared as data.

Every rule that decides what counts as a secret lives in this module, so the
redactor and the scanner can never disagree and a change to detection is a
change to ``RULESET_ID``.

Three kinds of rule:

1. A header deny-list. Matching headers are dropped from frames entirely.
2. Known key formats (``KNOWN_FORMATS``). Prefix rules carry a look-behind so a
   prefix inside a longer word (``task-...`` contains ``sk-``) does not match.
   A secret glued to preceding letters or digits is therefore left to the
   entropy rule.
3. High-entropy tokens: maximal runs of ``TOKEN_CHARS`` at least
   ``min_token_length`` long whose Shannon entropy is at least
   ``entropy_threshold`` bits per character (defaults in
   ``flightdeck.contracts.config.RedactionConfig``). Pure hex strings of length
   32, 40 or 64 and UUIDs are exempt because they are almost always content
   hashes, git object ids or record ids, and redacting them would break ids the
   agent must echo. Residual risk: a secret that happens to be formatted as
   32, 40 or 64 hex characters, or as a UUID, is not redacted by this rule.
   Tokens that look like file paths are judged segment by segment (see
   ``PATH_SEGMENT_PATTERN``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

RULESET_ID: Final[str] = "redact-v1"

PLACEHOLDER_PATTERN: Final[re.Pattern[str]] = re.compile(r"<redacted:[0-9a-f]{8}>")
"""What every secret is replaced with. Contains ``<``, ``:`` and ``>``, none of
which any rule accepts, so a placeholder is never redacted again."""

HEADER_DENY_LIST: Final[frozenset[str]] = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "api-key",
        "x-goog-api-key",
        "x-auth-token",
        "x-amz-security-token",
    }
)
"""Lower-case header names that never reach a recorded frame."""


@dataclass(frozen=True, slots=True)
class SecretRule:
    """One known key format.

    ``anchors`` are literal substrings at least one of which every match
    contains (compared in lower case when ``ignore_case``); a text without any
    of them is skipped with a substring search instead of a regex scan.
    ``secret_group`` names the part of the match that is the secret (for
    example the token after ``Bearer``); the whole match when None.
    """

    name: str
    pattern: str
    anchors: tuple[str, ...]
    secret_group: str | None = None
    ignore_case: bool = False


def _word_start(prefix: str) -> str:
    """``prefix`` followed by a look-behind that rejects it when it continues a
    longer word (``task-`` contains ``sk-``). The pattern still starts with the
    literal, so the regex engine can search for it quickly."""
    return f"{prefix}(?<![A-Za-z0-9]{prefix})"


KNOWN_FORMATS: Final[tuple[SecretRule, ...]] = (
    SecretRule(
        "pem_private_key",
        r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----[\s\S]*?-----END (?:[A-Z0-9]+ )*PRIVATE KEY-----",
        ("-----BEGIN ",),
    ),
    SecretRule(
        "jwt", _word_start("eyJ") + r"[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*", ("eyJ",)
    ),
    SecretRule("openrouter_key", _word_start("sk-") + r"or-v1-[A-Za-z0-9]{20,}", ("sk-or-v1-",)),
    SecretRule("sk_ant_key", _word_start("sk-") + r"ant-[A-Za-z0-9_-]{20,}", ("sk-ant-",)),
    SecretRule(
        "openai_project_key",
        _word_start("sk-") + r"(?:proj|svcacct|admin)-[A-Za-z0-9_-]{20,}",
        ("sk-proj-", "sk-svcacct-", "sk-admin-"),
    ),
    SecretRule("openai_key", _word_start("sk-") + r"[A-Za-z0-9]{20,}", ("sk-",)),
    SecretRule("groq_key", _word_start("gsk_") + r"[A-Za-z0-9]{20,}", ("gsk_",)),
    SecretRule("aws_access_key_id", _word_start("AKIA") + r"[0-9A-Z]{16}", ("AKIA",)),
    SecretRule("github_pat", _word_start("github_pat_") + r"[A-Za-z0-9_]{20,}", ("github_pat_",)),
    SecretRule("github_token", _word_start("gh[po]_") + r"[A-Za-z0-9]{20,}", ("ghp_", "gho_")),
    SecretRule("slack_token", _word_start("xox[abprs]-") + r"[A-Za-z0-9-]{10,}", ("xox",)),
    SecretRule("google_api_key", _word_start("AIza") + r"[0-9A-Za-z_-]{35}", ("AIza",)),
    SecretRule(
        "bearer_token",
        r"\bbearer[ \t]+(?P<secret>(?=[A-Za-z._~+/-]*[0-9])[A-Za-z0-9._~+/-]{8,}=*)",
        ("bearer",),
        secret_group="secret",  # noqa: S106 - a regex group name, not a password
        ignore_case=True,
    ),
)
"""Rules are matched independently; overlapping matches are merged into one
secret, so no part of either survives. A bearer token must contain a digit,
which keeps prose such as "Bearer authentication" out."""

ENTROPY_RULE_NAME: Final[str] = "high_entropy"

TOKEN_CHARS: Final[str] = "A-Za-z0-9_+/=-"  # noqa: S105 - a character class, not a password
"""Characters a high-entropy token is made of (base64, base64url and key alphabets)."""

EXEMPT_HEX_LENGTHS: Final[frozenset[int]] = frozenset({32, 40, 64})
"""md5 or uuid without hyphens, sha1 and git object ids, sha256."""

HEX_PATTERN: Final[re.Pattern[str]] = re.compile(r"[0-9a-fA-F]+")
PATH_SEGMENT_PATTERN: Final[re.Pattern[str]] = re.compile(r"[A-Z]?[a-z0-9_-]*|[A-Z0-9_-]+")
"""A file path segment: lower case, one capitalised word, or upper case. A token with ``/``
whose segments all look like this is a path, and only its segments are judged
by entropy. Random base64 with ``/`` nearly always mixes case inside a segment
(the probability that 40 random base64 characters contain no upper-case letter
is about 1e-9), so keys such as cloud secret keys are still judged whole."""

IDENTIFIER_WORD_PATTERN: Final[re.Pattern[str]] = re.compile(r"[a-z]+|[A-Z][a-z]*|[A-Z]+|[0-9a-f]{1,16}")
"""One word of a snake_case or kebab-case identifier: letters in one case, or a short
hex id. A token with ``_`` or ``-`` whose words all look like this
(``flightdeck_replay_in_process``, ``sim-branches-loop-139bae4d5778``) is judged word
by word, like a path. Random keys mix case, or letters beyond f with digits, inside a
word (a random six-character base-36 word is all hex with probability about 0.008),
so keys with separators are still judged whole."""

UUID_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
