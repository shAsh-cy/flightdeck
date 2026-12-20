"""flightdeck.toml format. Secrets never live here: only the names of the
environment variables (or a chmod 600 file outside the repository) that hold them."""

from __future__ import annotations

from typing import Annotated, Literal

import msgspec

PositiveInt = Annotated[int, msgspec.Meta(ge=1)]
Probability = Annotated[float, msgspec.Meta(gt=0.0, lt=1.0)]


class ProjectConfig(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    suite: str = "flightdeck_subjects.suite:SUITE"
    """Import string of the Suite object (flightdeck.contracts.ports.Suite)."""
    cassettes: str = "cassettes"
    results: str = "results"
    site_data: str = "site/data"
    fault_plans: str = "faultplans"
    local_dir: str = ".flightdeck-local"
    """Run store, logs and other machine-local state. Never committed."""


class Limits(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    requests_per_minute: PositiveInt | None = None
    requests_per_day: PositiveInt | None = None
    tokens_per_minute: PositiveInt | None = None
    tokens_per_day: PositiveInt | None = None


class ProviderConfig(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    kind: Literal["simulated", "openai"]
    model: str
    base_url: str = ""
    api_key_env: str | None = None
    """Name of the environment variable holding the key. Never the key itself."""
    api_key_file: str | None = None
    """Path to a chmod 600 file outside the repository holding the key."""
    concurrency: PositiveInt = 1
    timeout_s: Annotated[float, msgspec.Meta(gt=0)] = 120.0
    """Bound on one HTTP request to the provider."""
    trial_timeout_s: Annotated[float, msgspec.Meta(gt=0)] = 600.0
    """Wall-clock bound on one whole trial; a trial that reaches it is ``errored``. Raise it
    for slow local models: a 12-call task at 50 s per call needs more than 600 s."""
    limits: Limits = Limits()
    competence: Annotated[float, msgspec.Meta(ge=0.0, le=1.0)] = 0.9
    """simulated only: probability of the correct action at each decision."""
    extra_body: dict[str, object] = msgspec.field(default_factory=dict)
    """Fields merged into every request body, for example chat_template_kwargs."""


class GateConfig(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    alpha: Probability = 0.05
    beta: Probability = 0.20
    min_effect: Probability = 0.20
    """Minimum detectable absolute drop in per-trial success rate."""
    reference_success: Probability = 0.80
    """Not read by the gate since the q1 change in ADR 0012 (q1 is the worst case over
    baseline rates). Kept so existing configuration files still load."""
    budget_trials: PositiveInt = 400
    fixed_n: PositiveInt = 8
    fault_plans: tuple[str, ...] = ("clean", "mixed-30")
    seed: int = 20261219
    trials_per_key: PositiveInt = 8


class RetentionConfig(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    keep_runs_per_suite: PositiveInt = 20
    log_max_bytes: PositiveInt = 5 * 1024 * 1024
    log_backups: PositiveInt = 3


class GatewayConfig(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    host: Literal["127.0.0.1"] = "127.0.0.1"
    port: Annotated[int, msgspec.Meta(ge=0, le=65535)] = 0
    allowed_upstream_hosts: tuple[str, ...] = (
        "127.0.0.1",
        "localhost",
        "api.groq.com",
        "openrouter.ai",
    )


class RedactionConfig(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    salt_file: str = "~/.config/flightdeck/redaction-salt"
    """Per-repository salt kept outside the repository. Created on first use, chmod 600."""
    entropy_threshold: Annotated[float, msgspec.Meta(gt=0)] = 4.0
    min_token_length: PositiveInt = 24


class Config(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    project: ProjectConfig = ProjectConfig()
    providers: dict[str, ProviderConfig] = msgspec.field(default_factory=dict)
    gate: GateConfig = GateConfig()
    retention: RetentionConfig = RetentionConfig()
    gateway: GatewayConfig = GatewayConfig()
    redaction: RedactionConfig = RedactionConfig()
