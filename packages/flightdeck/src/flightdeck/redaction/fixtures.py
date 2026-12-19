"""Scanner and redactor fixtures for rule set redact-v1.

``KNOWN_SECRETS`` holds one fake secret per rule. Each must be found by its
rule and must not survive redaction. The values are assembled from pieces so
that no complete key-shaped literal appears in the source, which keeps
repository secret scanners quiet; none of them is a real credential.

``BENIGN`` holds high-entropy or key-like text that is not a secret and must
produce no finding:

- sha256 hex digests (64 hex), git object ids and sha1 digests (40 hex) and md5
  digests (32 hex): pure hex of exactly these lengths is treated as a hash.
- UUIDs in canonical 8-4-4-4-12 form, either case: treated as ids.
- Placeholders written by the redactor: never matched by any rule.
- Identifiers that contain a key prefix inside a longer word (``task-...``
  contains ``sk-``): prefix rules require the prefix to start a word.
- File paths: a token with ``/`` whose segments are each lower case, one
  capitalised word or upper case is judged segment by segment.
- Ordinary identifiers, timestamps and prose about bearer tokens: below
  the entropy threshold, or without the digit a bearer token must contain.

Hex strings of other lengths are not exempt; they are below the default
entropy threshold of 4.0 bits per character unless their digits are perfectly
balanced, since 16 symbols carry at most 4 bits.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

__all__ = ["BENIGN", "KNOWN_SECRETS", "BenignFixture", "SecretFixture"]


@dataclass(frozen=True, slots=True)
class SecretFixture:
    rule: str
    secret: str
    context: str
    """Text the secret appears in; ``{}`` marks where."""

    @property
    def text(self) -> str:
        return self.context.format(self.secret)


@dataclass(frozen=True, slots=True)
class BenignFixture:
    name: str
    text: str


_ALNUM: Final[str] = "Ab3dEf6hIj9kLm2nOp5qRs8tUv1wXy4z"
_PEM_BODY: Final[str] = (
    "MIIBOgIBAAJBAKj34GkxFhD90vcNLYLInFEX6Ppy1tPf9Cnzj4p4WGeKLs1Pt8Qu\nKUpRKfFLfRYC9AIKjbJTWit+CqvjWYzvQwECAwEAAQ=="
)

KNOWN_SECRETS: Final[tuple[SecretFixture, ...]] = (
    SecretFixture("openai_key", "sk-" + _ALNUM + "Zz09", 'api_key = "{}"'),
    SecretFixture("openai_project_key", "sk-proj-" + _ALNUM + "_x-Y", "OPENAI_API_KEY={}"),
    SecretFixture("openrouter_key", "sk-or-v1-" + "0f9e8d7c6b5a4" * 4, "token: {}"),
    SecretFixture("sk_ant_key", "sk-ant-" + "api03-" + _ALNUM + "-AA", "x={} y"),
    SecretFixture("groq_key", "gsk_" + _ALNUM + "Qq7Ww8", "{}"),
    SecretFixture("aws_access_key_id", "AKIA" + "IOSFODNN7" + "EXAMPLE", "aws_access_key_id={}"),
    SecretFixture("github_token", "ghp_" + _ALNUM + "Gh12", "git push https://{}@host/repo"),
    SecretFixture("github_token", "gho_" + _ALNUM + "Ho34", "oauth {}"),
    SecretFixture("github_pat", "github_pat_" + "11ABCDEFG0" + "_" + _ALNUM, "pat={}"),
    SecretFixture("slack_token", "xoxb-" + "123456789012-" + "1234567890123-" + _ALNUM[:24], "{} in slack"),
    SecretFixture("google_api_key", "AIza" + "Sy" + _ALNUM + "-", "key={}&q=1"),
    SecretFixture(
        "jwt",
        "eyJhbGciOiJIUzI1NiJ9"
        + "."
        + "eyJzdWIiOiIxMjM0NTY3ODkwIn0"
        + "."
        + "dBjftJeZ4CVPmB92K27uhbUJU1p1r_wW1gFWFOEjXk",
        "cookie {} end",
    ),
    SecretFixture(
        "pem_private_key",
        "-----BEGIN RSA " + "PRIVATE KEY-----\n" + _PEM_BODY + "\n-----END RSA " + "PRIVATE KEY-----",
        "key:\n{}\n",
    ),
    SecretFixture("bearer_token", "tok" + "en.4f2a." + "9c1e", "Authorization: Bearer {}"),
    SecretFixture("high_entropy", "q8Zr2LwT9vXk4NfB7mHc" + "1PdY6sJg3RaE5uWo0Ki", "session {} ok"),
    SecretFixture("high_entropy", "wJalrXUtnFEMI/K7MDENG/" + "bPxRfiCYEXAMPLEKEY", "aws_secret: {}"),
)

BENIGN: Final[tuple[BenignFixture, ...]] = (
    BenignFixture("sha256", "4f8b42c22dd3729b519ba6f68d2da7cc5b2d606d05daed5ad5128cc03e6c6358"),
    BenignFixture("git_commit", "commit e85246fa0d2b3c4e5f60718293a4b5c6d7e8f901"),
    BenignFixture("sha1", "da39a3ee5e6b4b0d3255bfef95601890afd80709"),
    BenignFixture("md5", "d41d8cd98f00b204e9800998ecf8427e"),
    BenignFixture("uuid", "order 123e4567-e89b-12d3-a456-426614174000 shipped"),
    BenignFixture("uuid_upper", "F47AC10B-58CC-4372-A567-0E02B2C3D479"),
    BenignFixture("placeholder", "api_key = <redacted:0123abcd>"),
    BenignFixture("bearer_placeholder", "Authorization: Bearer <redacted:89ab4567>"),
    BenignFixture("kebab_identifier", "see task-management-system-overview-page"),
    BenignFixture("sk_inside_word", "risk-assessment-framework-document-v2"),
    BenignFixture("snake_identifier", "get_customer_order_history_by_id"),
    BenignFixture("path", "/usr/local/lib/python3.13/site-packages/flightdeck/__init__.py"),
    BenignFixture("home_path", "/Users/alice/Documents/Projects/flightdeck-regression-suite/README"),
    BenignFixture("timestamp", "2026-12-19T21:05:05+00:00"),
    BenignFixture("bearer_prose", "Bearer authentication sends a token in a header."),
)
