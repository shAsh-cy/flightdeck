"""redact-v1 rules: every known format is found, benign high-entropy text is not."""

from __future__ import annotations

import math

import pytest

from flightdeck.contracts.config import RedactionConfig
from flightdeck.redaction import RULESET_ID, SecretMatcher
from flightdeck.redaction.fixtures import BENIGN, KNOWN_SECRETS, BenignFixture, SecretFixture
from flightdeck.redaction.matcher import decode_text, shannon_entropy
from flightdeck.redaction.rules import ENTROPY_RULE_NAME, KNOWN_FORMATS

MATCHER = SecretMatcher.from_config(RedactionConfig())


def test_ruleset_id_is_versioned() -> None:
    assert RULESET_ID == "redact-v1"


def test_every_known_format_has_a_fixture() -> None:
    covered = {fixture.rule for fixture in KNOWN_SECRETS}
    assert covered == {rule.name for rule in KNOWN_FORMATS} | {ENTROPY_RULE_NAME}


@pytest.mark.parametrize("fixture", KNOWN_SECRETS, ids=lambda f: f.rule)
def test_known_secret_is_found_by_its_rule_at_its_span(fixture: SecretFixture) -> None:
    matches = MATCHER.find(fixture.text)
    assert [m.rule for m in matches] == [fixture.rule]
    start = fixture.text.index(fixture.secret)
    assert (matches[0].start, matches[0].end) == (start, start + len(fixture.secret))


@pytest.mark.parametrize("fixture", BENIGN, ids=lambda f: f.name)
def test_benign_text_is_not_a_finding(fixture: BenignFixture) -> None:
    assert MATCHER.find(fixture.text) == []


def test_bearer_rule_covers_only_the_token() -> None:
    text = "Authorization: bearer abc123def456"
    [match] = MATCHER.find(text)
    assert text[match.start : match.end] == "abc123def456"


def test_prefix_inside_a_longer_word_is_not_a_key() -> None:
    assert MATCHER.find("ask-" + "a" * 30) == []
    assert MATCHER.find("xAKIA" + "B" * 16) == []


def test_specific_sk_prefixes_win_over_the_general_rule() -> None:
    [match] = MATCHER.find("sk-or-v1-" + "ab12" * 10)
    assert match.rule == "openrouter_key"


@pytest.mark.parametrize("length", [32, 40, 64])
def test_hex_of_hash_lengths_is_exempt(length: int) -> None:
    token = ("0123456789abcdef" * 4)[:length]
    assert MATCHER.find(token) == []
    assert MATCHER.find(token.upper()) == []


def test_balanced_hex_of_other_lengths_is_not_exempt() -> None:
    token = "0123456789abcdef" * 3
    assert len(token) == 48
    assert [m.rule for m in MATCHER.find(token)] == [ENTROPY_RULE_NAME]


def test_entropy_threshold_and_length_come_from_configuration() -> None:
    token = "q8Zr2LwT9vXk4NfB"
    assert MATCHER.find(token) == []
    short = SecretMatcher(entropy_threshold=3.0, min_token_length=12)
    assert [m.rule for m in short.find(token)] == [ENTROPY_RULE_NAME]
    strict = SecretMatcher(entropy_threshold=6.0, min_token_length=12)
    assert strict.find(token) == []


def test_matcher_rejects_nonsense_settings() -> None:
    with pytest.raises(ValueError, match="min_token_length"):
        SecretMatcher(entropy_threshold=4.0, min_token_length=0)
    with pytest.raises(ValueError, match="entropy_threshold"):
        SecretMatcher(entropy_threshold=0.0, min_token_length=24)


def test_path_with_a_random_segment_is_still_a_finding() -> None:
    text = "/srv/data/q8Zr2LwT9vXk4NfB7mHc1PdY6sJg3RaE/file"
    assert [m.rule for m in MATCHER.find(text)] == [ENTROPY_RULE_NAME]


@pytest.mark.parametrize(
    "identifier",
    [
        "flightdeck_replay_in_process",
        "sim-branches-loop-139bae4d5778",
        "Payment_Gateway-RETRY_after-deadbeef",
    ],
)
def test_long_identifiers_made_of_words_are_not_findings(identifier: str) -> None:
    assert MATCHER.find(identifier) == []


@pytest.mark.parametrize(
    "token",
    [
        "q8zr2l-wt9vxk-4nfb7m-hc1pdy-6sjg3r-aewx5u",  # one case, letters beyond f with digits
        "Q8Zr2Lw_T9vXk4N_fB7mHc1_PdY6sJg_3RaE5uW",  # mixed case inside each word
    ],
)
def test_random_keys_with_separators_are_still_findings(token: str) -> None:
    assert [m.rule for m in MATCHER.find(token)] == [ENTROPY_RULE_NAME]


def test_entropy_tokens_never_overlap_known_secrets() -> None:
    secret = KNOWN_SECRETS[0].secret
    text = "q8Zr2LwT9vXk4NfB7mHc1PdY6sJg3RaE5uWo0Ki_" + secret
    matches = MATCHER.find(text)
    assert [m.rule for m in matches] == [ENTROPY_RULE_NAME, "openai_key"]
    assert matches[0].end <= matches[1].start


def test_replace_returns_the_same_object_when_nothing_matches() -> None:
    text = "nothing to see here"
    assert MATCHER.replace(text, lambda s: "X") is text


def test_shannon_entropy_values() -> None:
    assert shannon_entropy("") == 0.0
    assert shannon_entropy("aaaa") == 0.0
    assert math.isclose(shannon_entropy("abcd"), 2.0)


def test_decode_text_round_trips_any_bytes() -> None:
    assert decode_text("é".encode()) == ("é", "utf-8")
    text, codec = decode_text(b"\xff\xfe")
    assert codec == "latin-1"
    assert text.encode(codec) == b"\xff\xfe"


def test_overlapping_matches_merge_into_one_secret() -> None:
    jwt = next(f.secret for f in KNOWN_SECRETS if f.rule == "jwt")
    text = "Authorization: Bearer " + jwt + " trailing"
    [match] = MATCHER.find(text)
    assert match.rule == "jwt"
    assert text[match.start : match.end] == jwt


def test_partially_overlapping_known_matches_cover_their_union() -> None:
    key = "sk-" + "A1" * 15
    text = "Bearer " + key + "-tail9"
    [match] = MATCHER.find(text)
    assert text[match.start : match.end] == key + "-tail9"
