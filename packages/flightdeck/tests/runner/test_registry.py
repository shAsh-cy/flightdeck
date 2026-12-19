"""The trial registry the gateway routes by."""

from __future__ import annotations

import pytest
from fakes import FakeSession

from flightdeck.contracts.errors import ConfigError, ProviderError
from flightdeck.gateway.ports import SessionRegistry
from flightdeck.runner.observe import TrialIncidents
from flightdeck.runner.registry import TrialRegistry


def test_registry_routes_tokens_and_collects_gateway_failures() -> None:
    registry: SessionRegistry = TrialRegistry()
    assert isinstance(registry, TrialRegistry)
    session, incidents = FakeSession.__new__(FakeSession), TrialIncidents()
    registry.register("tok", session, incidents)  # type: ignore[arg-type]
    with pytest.raises(ConfigError, match="already in use"):
        registry.register("tok", session, incidents)  # type: ignore[arg-type]
    assert registry.get("tok") is session
    assert registry.get("other") is None
    assert registry.info("tok") is None
    failure = ProviderError("upstream 502")
    registry.report_infrastructure_error("tok", failure)
    registry.report_infrastructure_error("gone", failure)
    assert incidents.infrastructure is failure
    registry.unregister("tok")
    registry.unregister("tok")
    assert len(registry) == 0
