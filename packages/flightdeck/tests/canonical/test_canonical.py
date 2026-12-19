"""Canonical JSON, hashing, seeds and the virtual clock."""

from __future__ import annotations

import json
import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from flightdeck.canonical.clock import VirtualClock
from flightdeck.canonical.hashing import hash_value, request_key, sha256_hex
from flightdeck.canonical.json import CanonicalError, canonical
from flightdeck.canonical.seeds import choice_index, uniform
from flightdeck_core.types import Channel

json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False, allow_infinity=False) | st.text(),
    lambda inner: st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=8), inner, max_size=4),
    max_leaves=20,
)


def test_canonical_sorts_keys_and_drops_whitespace() -> None:
    assert canonical({"b": 1, "a": [1, {"d": 2, "c": 3}]}) == b'{"a":[1,{"c":3,"d":2}],"b":1}'


def test_canonical_floats_are_shortest_round_trip_and_ints_unchanged() -> None:
    assert canonical([0.1, 1e300, 10**30]) == b"[0.1,1e300,1000000000000000000000000000000]"


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, {"x": [math.nan]}])
def test_canonical_rejects_non_finite(bad: object) -> None:
    with pytest.raises(CanonicalError):
        canonical(bad)


@pytest.mark.parametrize("bad", [{1, 2}, {1: "x"}, b"bytes", object()])
def test_canonical_rejects_non_json_types(bad: object) -> None:
    with pytest.raises(CanonicalError):
        canonical(bad)


def test_canonical_accepts_structs_and_tuples() -> None:
    from flightdeck_core.types import Channel, InjectedFault

    fault = InjectedFault(operator="rate_limit", channel=Channel.TOOL, target="t")
    assert canonical(fault).startswith(b'{"attempt":0,"channel":"tool"')
    assert canonical((1, 2)) == b"[1,2]"


@given(json_values)
def test_canonical_round_trips_and_is_stable(value: object) -> None:
    encoded = canonical(value)
    assert canonical(json.loads(encoded)) == encoded


def test_request_key_separates_channels() -> None:
    body = {"method": "tools/list"}
    assert request_key(Channel.TOOL, body) != request_key(Channel.MODEL, body)
    assert request_key(Channel.TOOL, body) == sha256_hex(b"tool\x00" + canonical(body))
    assert hash_value(body) == sha256_hex(canonical(body))


def test_uniform_is_deterministic_and_in_range() -> None:
    coords = ("plan", 1, "refunds", "refunds-01", 0, "tool", "issue_refund", 0, 0, "rule:0")
    u = uniform(*coords)
    assert u == uniform(*coords)
    assert 0.0 <= u < 1.0
    assert u != uniform(*coords[:-1], "rule:1")


@given(st.lists(st.integers(), min_size=1, max_size=6))
def test_uniform_range_property(coords: list[int]) -> None:
    assert 0.0 <= uniform(*coords) < 1.0


def test_uniform_is_roughly_uniform() -> None:
    draws = [uniform("bucket", i) for i in range(4000)]
    buckets = [sum(1 for d in draws if b / 4 <= d < (b + 1) / 4) for b in range(4)]
    assert all(850 < count < 1150 for count in buckets)


def test_choice_index_bounds() -> None:
    assert choice_index(0.0, 3) == 0
    assert choice_index(0.999999, 3) == 2
    with pytest.raises(ValueError, match="n >= 1"):
        choice_index(0.5, 0)


async def test_virtual_clock_moves_only_forward() -> None:
    clock = VirtualClock()
    clock.advance(5)
    await clock.sleep(1.5)
    assert clock.now_ms() == 1505
    with pytest.raises(ValueError, match="backwards"):
        clock.advance(-1)
    with pytest.raises(ValueError, match="negative"):
        await clock.sleep(-1)
    with pytest.raises(ValueError, match="start_ms"):
        VirtualClock(-1)


def test_hmac_sha256_hex_matches_rfc_4231_case_2() -> None:
    from flightdeck.canonical.hashing import hmac_sha256_hex

    digest = hmac_sha256_hex(b"Jefe", b"what do ya want for nothing?")
    assert digest == "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"
