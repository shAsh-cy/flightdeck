"""Contract structs validate what they should and reject what they should not."""

from __future__ import annotations

import tomllib
from pathlib import Path

import msgspec
import pytest

from flightdeck.contracts.config import Config
from flightdeck.contracts.faultplan import FaultPlan, Persistence

ROOT = Path(__file__).resolve().parents[4]


def test_repository_config_is_valid() -> None:
    config = msgspec.convert(tomllib.loads((ROOT / "flightdeck.toml").read_text()), Config)
    assert config.gateway.host == "127.0.0.1"
    assert all(p.api_key_env is None or p.api_key_env.endswith("_API_KEY") for p in config.providers.values())


def test_gateway_cannot_bind_beyond_loopback() -> None:
    with pytest.raises(msgspec.ValidationError):
        msgspec.convert({"gateway": {"host": "0.0.0.0"}}, Config)


def test_fault_plan_parses_and_defaults() -> None:
    plan = msgspec.convert(
        tomllib.loads('id = "p"\n[[rules]]\nchannel = "tool"\noperator = "rate_limit"\nprobability = 0.3\n'),
        FaultPlan,
    )
    assert plan.rules[0].persistence is Persistence.TRANSIENT
    assert plan.rules[0].target == "*"


@pytest.mark.parametrize(
    "rule",
    [
        {"channel": "tool", "operator": "x", "probability": 1.5},
        {"channel": "disk", "operator": "x", "probability": 0.1},
        {"channel": "tool", "operator": "x", "probability": 0.1, "surprise": True},
        {"channel": "tool", "operator": "../etc", "probability": 0.1, "target": "a b"},
    ],
)
def test_fault_plan_rejects_invalid_rules(rule: dict[str, object]) -> None:
    with pytest.raises(msgspec.ValidationError):
        msgspec.convert({"id": "p", "rules": [rule]}, FaultPlan)
