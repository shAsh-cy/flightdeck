"""The redactor: deterministic placeholders, minimal re-encoding, same object when clean."""

from __future__ import annotations

import json
import re

import pytest

from flightdeck.contracts.config import RedactionConfig
from flightdeck.redaction import RedactionError, Redactor, SecretMatcher
from flightdeck.redaction.fixtures import KNOWN_SECRETS, SecretFixture
from flightdeck.redaction.rules import PLACEHOLDER_PATTERN
from flightdeck_core.types import Channel, Direction, Frame, FrameKind

SALT = bytes(range(32))
REDACTOR = Redactor.from_config(RedactionConfig(), SALT)
KEY = KNOWN_SECRETS[0].secret


def frame(body: bytes, headers: tuple[tuple[str, str], ...] = ()) -> Frame:
    return Frame(
        channel=Channel.TOOL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.REQUEST,
        body=body,
        method="tools/call",
        headers=headers,
    )


def test_placeholder_is_hmac_prefix_and_deterministic() -> None:
    first = REDACTOR.placeholder(KEY)
    assert PLACEHOLDER_PATTERN.fullmatch(first)
    assert REDACTOR.placeholder(KEY) == first
    assert Redactor.from_config(RedactionConfig(), SALT).placeholder(KEY) == first


def test_placeholder_depends_on_salt_and_secret() -> None:
    other_salt = Redactor.from_config(RedactionConfig(), bytes(32))
    assert other_salt.placeholder(KEY) != REDACTOR.placeholder(KEY)
    assert REDACTOR.placeholder(KEY + "x") != REDACTOR.placeholder(KEY)


def test_short_salt_is_refused() -> None:
    with pytest.raises(RedactionError):
        Redactor(b"short", SecretMatcher.from_config(RedactionConfig()))


@pytest.mark.parametrize("fixture", KNOWN_SECRETS, ids=lambda f: f.rule)
def test_known_secret_does_not_survive_in_a_json_string(fixture: SecretFixture) -> None:
    body = json.dumps({"params": {"arguments": {"note": fixture.text}}}).encode()
    redacted = REDACTOR.redact_frame(frame(body))
    assert fixture.secret.encode() not in redacted.body
    note = json.loads(redacted.body)["params"]["arguments"]["note"]
    assert PLACEHOLDER_PATTERN.search(note)


def test_unchanged_frame_is_the_same_object() -> None:
    clean = frame(b'{"jsonrpc":"2.0","id":1,"method":"tools/call"}', (("content-type", "application/json"),))
    assert REDACTOR.redact_frame(clean) is clean


def test_unchanged_frame_with_escapes_is_the_same_object() -> None:
    clean = frame(b'{"path":"a\\/b","quote":"\\"x\\""}')
    assert REDACTOR.redact_frame(clean) is clean


def test_json_is_reencoded_compactly_in_original_key_order() -> None:
    body = b'{"z": 1, "a": "' + KEY.encode() + b'", "m": [1, 2.5, null, true]}'
    redacted = REDACTOR.redact_frame(frame(body)).body
    placeholder = REDACTOR.placeholder(KEY)
    assert redacted == b'{"z":1,"a":"' + placeholder.encode() + b'","m":[1,2.5,null,true]}'


def test_secret_hidden_behind_json_escapes_is_found() -> None:
    escaped = KEY.replace("s", "\\u0073", 1)
    body = ('{"k":"' + escaped + '"}').encode()
    redacted = REDACTOR.redact_frame(frame(body)).body
    assert json.loads(redacted) == {"k": REDACTOR.placeholder(KEY)}


def test_object_keys_are_redacted() -> None:
    body = json.dumps({KEY: 1}).encode()
    assert json.loads(REDACTOR.redact_frame(frame(body)).body) == {REDACTOR.placeholder(KEY): 1}


def test_invalid_json_is_redacted_as_text_keeping_other_bytes() -> None:
    body = b"not json: " + KEY.encode() + b" tail"
    assert (
        REDACTOR.redact_frame(frame(body)).body
        == b"not json: " + REDACTOR.placeholder(KEY).encode() + b" tail"
    )


def test_non_utf8_body_keeps_every_other_byte() -> None:
    body = b"\xff\xfe " + KEY.encode() + b" \x80"
    redacted = REDACTOR.redact_frame(frame(body)).body
    assert redacted == b"\xff\xfe " + REDACTOR.placeholder(KEY).encode() + b" \x80"


def test_deeply_nested_json_falls_back_to_text() -> None:
    body = b"[" * 5000 + b'"' + KEY.encode() + b'"' + b"]" * 5000
    redacted = REDACTOR.redact_frame(frame(body)).body
    assert KEY.encode() not in redacted


def test_deny_listed_headers_are_dropped_and_values_redacted() -> None:
    headers = (
        ("content-type", "application/json"),
        ("Authorization", "Bearer abc123def456"),
        ("cookie", "session=1"),
        ("mcp-session-id", KEY),
    )
    redacted = REDACTOR.redact_frame(frame(b"{}", headers))
    assert redacted.headers == (
        ("content-type", "application/json"),
        ("mcp-session-id", REDACTOR.placeholder(KEY)),
    )
    assert redacted.body == b"{}"


def test_redaction_is_idempotent_and_never_touches_placeholders() -> None:
    once = REDACTOR.redact_frame(frame(json.dumps({"a": KNOWN_SECRETS[5].text}).encode()))
    assert REDACTOR.redact_frame(once) is once


def test_text_redaction_replaces_each_secret_with_its_own_placeholder() -> None:
    other = KNOWN_SECRETS[1].secret
    text = f"{KEY} and {other} and {KEY}"
    redacted = REDACTOR.redact_text(text)
    first, second = REDACTOR.placeholder(KEY), REDACTOR.placeholder(other)
    assert redacted == f"{first} and {second} and {first}"
    assert len(set(re.findall(PLACEHOLDER_PATTERN, redacted))) == 2


def test_redactor_satisfies_the_core_protocol() -> None:
    from flightdeck_core.types import Redactor as RedactorProtocol

    assert isinstance(REDACTOR, RedactorProtocol)
