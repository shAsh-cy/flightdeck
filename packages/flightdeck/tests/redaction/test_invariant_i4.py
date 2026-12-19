"""I4: no value matched by the redaction rules survives redaction.

Secrets of every known format are embedded at random places (as whole values,
inside longer strings, and as object keys) in random JSON frames on both
channels. After redaction no secret text remains, no rule matches any string,
and redacting again changes nothing. Secrets are separated from surrounding
text by a delimiter: prefix rules deliberately do not match a prefix that
continues a longer word (see flightdeck.redaction.rules).
"""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from flightdeck.contracts.config import RedactionConfig
from flightdeck.redaction import Redactor, SecretMatcher
from flightdeck.redaction.fixtures import KNOWN_SECRETS
from flightdeck_core.types import Channel, Direction, Frame, FrameKind

REDACTOR = Redactor.from_config(RedactionConfig(), b"i4-fixed-test-salt-0123456789abc")
MATCHER = SecretMatcher.from_config(RedactionConfig())
DELIMITERS = list(" \n\t,;:\"'()[]{}<>!?@#&*|")
SECRETS = [(fixture.secret, fixture.text) for fixture in KNOWN_SECRETS]
"""Each secret with the context its rule needs (a bearer token needs ``Bearer``)."""

scalars = (
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False, allow_infinity=False) | st.text()
)
json_values = st.recursive(
    scalars,
    lambda inner: st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=10), inner, max_size=4),
    max_leaves=15,
)


@st.composite
def secret_strings(draw: st.DrawFn) -> tuple[str, str]:
    secret, text = draw(st.sampled_from(SECRETS))
    if draw(st.booleans()):
        return secret, text
    before = draw(st.text(max_size=12)) + draw(st.sampled_from(DELIMITERS))
    after = draw(st.sampled_from(DELIMITERS)) + draw(st.text(max_size=12))
    return secret, before + text + after


@st.composite
def frames_with_secrets(draw: st.DrawFn) -> tuple[Frame, list[str]]:
    root: list[object] = [draw(json_values)]
    secrets: list[str] = []
    for _ in range(draw(st.integers(min_value=1, max_value=3))):
        secret, text = draw(secret_strings())
        secrets.append(secret)
        _insert(draw, root, text)
    body = json.dumps(root[0], ensure_ascii=draw(st.booleans())).encode()
    channel = draw(st.sampled_from(Channel))
    frame = Frame(channel=channel, direction=Direction.TO_UPSTREAM, kind=FrameKind.REQUEST, body=body)
    return frame, secrets


def _insert(draw: st.DrawFn, root: list[object], text: str) -> None:
    """Walk down a random path and add ``text`` there as a list item, value or key."""
    container: list[object] | dict[str, object] = root
    while True:
        children = container.values() if isinstance(container, dict) else container
        nested = [c for c in children if isinstance(c, list | dict)]
        if not nested or not draw(st.booleans()):
            break
        container = draw(st.sampled_from(nested))
    if isinstance(container, list):
        container.insert(draw(st.integers(0, len(container))), text)
    elif draw(st.booleans()):
        container[text] = draw(scalars)
    else:
        container[draw(st.text(max_size=5)) + "#k"] = text


def _strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _strings(item)


def check_i4(case: tuple[Frame, list[str]]) -> None:
    frame, secrets = case
    redacted = REDACTOR.redact_frame(frame)
    strings = list(_strings(json.loads(redacted.body)))
    for secret in secrets:
        assert not any(secret in s for s in strings)
    assert all(MATCHER.find(s) == [] for s in strings)
    assert REDACTOR.redact_frame(redacted) is redacted


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(frames_with_secrets())
def test_i4_no_known_secret_survives_redaction(case: tuple[Frame, list[str]]) -> None:
    check_i4(case)


@pytest.mark.slow
@settings(max_examples=2000, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(frames_with_secrets())
def test_i4_no_known_secret_survives_redaction_thoroughly(case: tuple[Frame, list[str]]) -> None:
    check_i4(case)


@settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(json_values)
def test_redaction_is_idempotent_on_arbitrary_json(value: object) -> None:
    frame = Frame(
        channel=Channel.MODEL,
        direction=Direction.TO_CLIENT,
        kind=FrameKind.RESPONSE,
        body=json.dumps(value).encode(),
    )
    once = REDACTOR.redact_frame(frame)
    assert REDACTOR.redact_frame(once) is once


@settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.text(), secret_strings())
def test_i4_holds_for_plain_text_bodies(prefix: str, case: tuple[str, str]) -> None:
    secret, text = case
    body = ("not json " + prefix + " " + text).encode()
    frame = Frame(channel=Channel.TOOL, direction=Direction.TO_CLIENT, kind=FrameKind.UNKNOWN, body=body)
    redacted = REDACTOR.redact_frame(frame).body.decode()
    assert secret not in redacted
    assert MATCHER.find(redacted) == []
