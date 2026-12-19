"""Composition root. The only place where adapters are constructed and wired.

Adapters from other packages are named in ``COMPONENTS`` and loaded by import
string, so each command needs only the packages it uses and the wiring is one
table to reconcile when packages change. Every factory here is small on purpose.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import json
import logging
import os
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol, cast

import msgspec
import uvicorn
from starlette.types import ASGIApp

from flightdeck.cli.doctor import Probe, SystemProbe
from flightdeck.cli.logs import configure_logging
from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.config import Config, GateConfig, ProviderConfig, RedactionConfig
from flightdeck.contracts.errors import ConfigError
from flightdeck.contracts.ports import (
    CassetteStageFactory,
    CassetteStore,
    FaultScheduleFactory,
    Provider,
    QuotaLedger,
    Suite,
    TaskLike,
)
from flightdeck.runner.executor import AgentBinding, GateExecutor
from flightdeck.runner.harness import Harness, make_workers
from flightdeck.runner.identity import code_identity, provider_identity
from flightdeck.runner.plan import SpecFactory
from flightdeck.runner.ports import (
    ClientTransportFactory,
    CoordinatorFactory,
    FaultStageFactory,
    GatewayRegistry,
    HarnessParts,
    LoadedPlanLike,
    PipelineFactory,
    ProviderUpstreamFactory,
    ProxySessionFactory,
    RendererFactory,
    ToolServe,
    TrajectorySessionFactory,
    TransportPairFactory,
    TransportUpstreamFactory,
    TrialCoordinates,
)
from flightdeck.runner.registry import TrialRegistry
from flightdeck.runner.store import NewRun, RunKind, SqliteRunStore
from flightdeck.runner.trial import ManifestInfo, TrialRunner
from flightdeck_core.types import Interceptor, Redactor, Upstream

logger = logging.getLogger(__name__)

COMPONENTS: Final[Mapping[str, str]] = {
    # Interceptor core, W1.
    "pipeline": "flightdeck_core.pipeline:Pipeline",
    "noop_policy": "flightdeck_core.pipeline:NoopPolicyStage",
    "memory_pair": "flightdeck_core.transports:memory_pair",
    "transport_upstream": "flightdeck_core.proxy:TransportUpstream",
    "proxy_session": "flightdeck_core.proxy:ProxySession",
    "client_transport": "flightdeck_core.sdk_bridge:ClientTransport",
    "serve_tool": "flightdeck_core.sdk_bridge:serve",
    # Cassettes, redaction and the trajectory session, W2.
    "cassette_store": "flightdeck.cassette:FilesystemCassetteStore",
    "cassette_stage": "flightdeck.cassette:CassetteStages",
    "replay_upstream": "flightdeck.cassette:ReplayUpstream",
    "normalisation_rules": "flightdeck.cassette:NORMALISATION_RULES",
    "redactor": "flightdeck.redaction:Redactor",
    "salt_store": "flightdeck.redaction:SaltStore",
    "redaction_rules": "flightdeck.redaction:RULESET_ID",
    "scan_paths": "flightdeck.redaction.scanner:scan_paths",
    "coordinator": "flightdeck.session:LocalCoordinator",
    "session": "flightdeck.session:TrajectorySession",
    # Fault plans, schedules and stages, W3.
    "load_plan": "flightdeck.faults:load_plan",
    "schedule": "flightdeck.faults:SeededSchedule",
    "fault_stage": "flightdeck.faults:FaultStage",
    "tool_renderer": "flightdeck.faults:ToolFaultRenderer",
    "model_renderer": "flightdeck.faults:ModelFaultRenderer",
    # Gateway, providers, quota and the stdio proxy, W4.
    "gateway_app": "flightdeck.gateway:create_gateway_app",
    "provider_upstream": "flightdeck.gateway:ProviderUpstream",
    "simulated_provider": "flightdeck.providers:SimulatedProvider",
    "openai_provider": "flightdeck.providers:OpenAICompatibleProvider",
    "quota_ledger": "flightdeck.quota:SqliteQuotaLedger",
    "run_proxy": "flightdeck.proxy:run_proxy",
    # Statistics, the gate and reports, W8 and W9.
    "run_gate": "flightdeck.gate.cli_entry:run_gate",
    "cohen_kappa": "flightdeck.stats.agreement:cohen_kappa",
    "run_report": "flightdeck.report.cli_entry:run_report",
}


class ComponentUnavailableError(ConfigError):
    """A component this command needs is not installed in this build."""


def load_object(target: str) -> object:
    """``module:attribute`` to the object it names."""
    module_name, _, attribute = target.partition(":")
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise ComponentUnavailableError(f"{target} is not available: {exc}") from exc
    try:
        return cast(object, getattr(module, attribute))
    except AttributeError:
        raise ComponentUnavailableError(
            f"{target} is not available: {module_name} has no {attribute}"
        ) from None


def component(name: str) -> object:
    return load_object(COMPONENTS[name])


# ---------------------------------------------------------------- configuration and paths


def load_config(path: Path) -> Config:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"no configuration file at {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path} is not valid TOML: {exc}") from exc
    try:
        return msgspec.convert(raw, Config)
    except msgspec.ValidationError as exc:
        raise ConfigError(f"{path}: {exc}") from exc


@dataclass(frozen=True, slots=True, kw_only=True)
class Paths:
    """Every location a command reads or writes, resolved against the config file's folder."""

    base: Path
    cassettes: Path
    results: Path
    site_data: Path
    fault_plans: Path
    local: Path

    @classmethod
    def of(cls, config: Config, config_path: Path) -> Paths:
        base = config_path.resolve().parent
        project = config.project
        return cls(
            base=base,
            cassettes=base / project.cassettes,
            results=base / project.results,
            site_data=base / project.site_data,
            fault_plans=base / project.fault_plans,
            local=base / project.local_dir,
        )

    @property
    def run_store(self) -> Path:
        return self.local / "runs.sqlite"

    @property
    def logs(self) -> Path:
        return self.local / "logs"

    @property
    def workers(self) -> Path:
        return self.local / "workers"

    @property
    def experiment_cassettes(self) -> Path:
        """Experiment trajectories stay machine-local: raw corpora are never published."""
        return self.local / "cassettes"

    @property
    def calibration(self) -> Path:
        return self.local / "calibration.json"


def load_calibration(path: Path) -> dict[str, float] | None:
    """``{"seconds_per_trial": {"<provider>": seconds}}``, or None when absent."""
    if not path.is_file():
        return None
    try:
        raw = msgspec.json.decode(path.read_bytes(), type=dict[str, dict[str, float]])
    except msgspec.MsgspecError as exc:
        raise ConfigError(f"{path} is not a valid calibration file: {exc}") from exc
    return raw.get("seconds_per_trial", {})


# ---------------------------------------------------------------- stores, suite, redaction


def run_store(paths: Paths) -> SqliteRunStore:
    return SqliteRunStore(paths.run_store)


def cassette_store(root: Path) -> CassetteStore:
    factory = cast(Callable[[Path], CassetteStore], component("cassette_store"))
    return factory(root)


def load_suite(config: Config) -> Suite:
    return cast(Suite, load_object(config.project.suite))


def agent_root(config: Config, agent: str) -> Path:
    """Where the agent's sources live: ``<suite package>.agents.<agent>`` when that exists,
    otherwise the suite's whole top-level package."""
    top = config.project.suite.partition(":")[0].split(".")[0]
    for name in (f"{top}.agents.{agent}", top):
        try:
            spec = importlib.util.find_spec(name)
        except (ImportError, ValueError):
            spec = None
        if spec is not None and spec.origin is not None:
            origin = Path(spec.origin)
            return origin.parent if origin.name == "__init__.py" else origin
    raise ConfigError(f"cannot find the sources of agent {agent!r}")


def agent_identity(config: Config, agent: str) -> str:
    return code_identity(agent, agent_root(config, agent))


class SaltSource(Protocol):
    """flightdeck.redaction.SaltStore: the per-repository salt kept outside the repository."""

    def load(self) -> bytes: ...


class SaltSourceType(Protocol):
    def from_config(self, config: RedactionConfig, repo_root: Path) -> SaltSource: ...


class RedactorType(Protocol):
    def from_config(self, config: RedactionConfig, salt: bytes) -> Redactor: ...


def redactor(config: Config, repo_root: Path) -> Redactor:
    """The redactor for this repository; the salt file is created on first use and must
    lie outside ``repo_root``."""
    salt = cast(SaltSourceType, component("salt_store")).from_config(config.redaction, repo_root).load()
    return cast(RedactorType, component("redactor")).from_config(config.redaction, salt)


def start_logging(config: Config, paths: Paths, redact: Redactor) -> logging.Handler:
    return configure_logging(paths.logs, config.retention, redact)


def manifest_info() -> ManifestInfo:
    return ManifestInfo(
        recorder_version=f"flightdeck {importlib.metadata.version('flightdeck')}",
        normalisation_rules=str(component("normalisation_rules")),
        redaction_rules=str(component("redaction_rules")),
    )


# ---------------------------------------------------------------- providers


def provider_config(config: Config, name: str, model: str | None) -> ProviderConfig:
    try:
        chosen = config.providers[name]
    except KeyError:
        raise ConfigError(
            f"no provider {name!r} in flightdeck.toml; known: {', '.join(config.providers)}"
        ) from None
    return chosen if model is None else msgspec.structs.replace(chosen, model=model)


def api_key(chosen: ProviderConfig) -> str | None:
    """The key from the named environment variable or the chmod 600 file. Never logged."""
    if chosen.api_key_env is not None:
        value = os.environ.get(chosen.api_key_env)
        if not value:
            raise ConfigError(f"set {chosen.api_key_env} to use this provider")
        return value
    if chosen.api_key_file is not None:
        return Path(chosen.api_key_file).expanduser().read_text(encoding="utf-8").strip()
    return None


class SimulatedProviders:
    """A simulated provider per trial: its draws are keyed on the plan and trial coordinates."""

    def __init__(self, suite: Suite, name: str, chosen: ProviderConfig) -> None:
        self._suite = suite
        self._name = name
        self._config = chosen
        self._build = cast(Callable[..., Provider], component("simulated_provider"))

    def for_trial(self, coordinates: TrialCoordinates, plan_hash: str) -> Provider:
        # The draw coordinates are the fault coordinates (ADR 0004); task_id selects the
        # policy's script for the task.
        return self._build(
            self._suite.simulated_policy(),
            plan_hash=plan_hash,
            seed=coordinates.seed,
            subject=coordinates.subject,
            task=coordinates.task,
            trial=coordinates.trial,
            competence=self._config.competence,
            task_id=coordinates.task,
        )


class SharedProvider:
    """One hosted provider for every trial; the quota ledger inside it bounds the run (I8)."""

    def __init__(self, provider: Provider) -> None:
        self._provider = provider

    def for_trial(self, coordinates: TrialCoordinates, plan_hash: str) -> Provider:  # noqa: ARG002 - shared on purpose
        return self._provider


def quota_ledger(paths: Paths, config: Config) -> QuotaLedger:
    limits = {name: chosen.limits for name, chosen in config.providers.items()}
    return cast(Callable[..., QuotaLedger], component("quota_ledger"))(path=paths.run_store, limits=limits)


def provider_source(
    config: Config, paths: Paths, suite: Suite, name: str, chosen: ProviderConfig
) -> SimulatedProviders | SharedProvider:
    if chosen.kind == "simulated":
        return SimulatedProviders(suite, name, chosen)
    build = cast(Callable[..., Provider], component("openai_provider"))
    provider = build(
        name=name,
        config=chosen,
        api_key=api_key(chosen),
        ledger=quota_ledger(paths, config),
        allowed_hosts=config.gateway.allowed_upstream_hosts,
    )
    return SharedProvider(provider)


# ---------------------------------------------------------------- fault plans


class DirectoryPlans:
    """Fault plans from ``<fault_plans>/<id>.toml``, each parsed once."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._load = cast(Callable[[Path], LoadedPlanLike], component("load_plan"))
        self._cache: dict[str, LoadedPlanLike] = {}

    def load(self, plan_id: str) -> LoadedPlanLike:
        if plan_id not in self._cache:
            path = self._root / f"{plan_id}.toml"
            if not path.is_file():
                raise ConfigError(f"no fault plan {plan_id!r} at {path}")
            self._cache[plan_id] = self._load(path)
        return self._cache[plan_id]


# ---------------------------------------------------------------- the harness


def gateway_registry() -> GatewayRegistry:
    """The runner owns the token-to-session map the gateway routes by."""
    return TrialRegistry()


def gateway(registry: GatewayRegistry) -> ASGIApp:
    return cast(Callable[[GatewayRegistry], ASGIApp], component("gateway_app"))(registry)


def harness_parts(
    paths: Paths, redact: Redactor, providers: SimulatedProviders | SharedProvider
) -> HarnessParts:
    registry = gateway_registry()
    return HarnessParts(
        pipeline=cast(PipelineFactory, component("pipeline")),
        memory_pair=cast(TransportPairFactory, component("memory_pair")),
        transport_upstream=cast(TransportUpstreamFactory, component("transport_upstream")),
        serve_tool=cast(ToolServe, component("serve_tool")),
        client_transport=cast(ClientTransportFactory, component("client_transport")),
        proxy=cast(ProxySessionFactory, component("proxy_session")),
        coordinator=cast(CoordinatorFactory, component("coordinator")),
        session=cast(TrajectorySessionFactory, component("session")),
        noop_policy=cast(Callable[[], Interceptor], component("noop_policy"))(),
        cassette_stage=cast(Callable[[], CassetteStageFactory], component("cassette_stage"))(),
        replay_upstream=cast(Callable[[], Upstream], component("replay_upstream")),
        fault_stage=cast(FaultStageFactory, component("fault_stage")),
        schedule=cast(FaultScheduleFactory, component("schedule")),
        tool_renderer=cast(RendererFactory, component("tool_renderer")),
        model_renderer=cast(RendererFactory, component("model_renderer")),
        redactor=redact,
        provider_upstream=cast(ProviderUpstreamFactory, component("provider_upstream")),
        gateway_app=gateway(registry),
        gateway_registry=registry,
        plans=DirectoryPlans(paths.fault_plans),
        providers=providers,
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class Assembly:
    """What record, replay, run and gate share: one provider, one corpus, one pool."""

    config: Config
    paths: Paths
    suite: Suite
    store: SqliteRunStore
    cassettes: CassetteStore
    harness: Harness
    factory: SpecFactory
    provider: ProviderConfig

    def runner_for(self, suite: Suite) -> TrialRunner:
        """Another suite (a candidate's code) on the same parts and pool."""
        return TrialRunner(
            self.harness.runner.parts, suite, self.cassettes, self.harness.runner.manifest_info
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Request:
    """What a command asks for: which provider and model, which corpus, how many workers."""

    config_path: Path
    provider: str
    model: str | None = None
    corpus: str = "sim"
    workers: int = 4
    agent: str = "loop"
    local_cassettes: bool = False
    """Experiments keep their trajectories under the machine-local folder."""


def assemble(request: Request) -> Assembly:
    config = load_config(request.config_path)
    paths = Paths.of(config, request.config_path)
    redact = redactor(config, paths.base)
    start_logging(config, paths, redact)
    suite = load_suite(config)
    chosen = provider_config(config, request.provider, request.model)
    parts = harness_parts(paths, redact, provider_source(config, paths, suite, request.provider, chosen))
    cassettes = cassette_store(paths.experiment_cassettes if request.local_cassettes else paths.cassettes)
    runner = TrialRunner(parts, suite, cassettes, manifest_info())
    harness = Harness(runner, make_workers(request.workers, paths.workers, suite), chosen.concurrency)
    tasks: dict[str, TaskLike] = {task.id: task for task in suite.tasks()}
    factory = SpecFactory(
        tasks=tasks,
        corpus=request.corpus,
        agent=request.agent,
        agent_id=agent_identity(config, request.agent),
        provider=request.provider,
        model=chosen.model,
        simulated=chosen.kind == "simulated",
        provider_id=provider_identity(request.provider, chosen),
    )
    store = run_store(paths)
    return Assembly(
        config=config,
        paths=paths,
        suite=suite,
        store=store,
        cassettes=cassettes,
        harness=harness,
        factory=factory,
        provider=chosen,
    )


class GateDeps:
    """What ``flightdeck.gate.cli_entry.run_gate(args, deps)`` receives (its GateDeps).

    Agents are named as on the command line and bound on first use to the configured
    suite and their code identity, so a stored outcome is only reused for the same code.
    """

    def __init__(self, assembly: Assembly, output: Callable[[str], None]) -> None:
        self.assembly = assembly
        self._output = output
        self._bindings: dict[str, AgentBinding] = {}

    @property
    def config(self) -> GateConfig:
        return self.assembly.config.gate

    @property
    def simulated(self) -> bool:
        return self.assembly.factory.simulated

    @property
    def store(self) -> SqliteRunStore:
        return self.assembly.store

    def task_ids(self) -> Sequence[str]:
        return sorted(self.assembly.factory.tasks)

    def output(self, text: str) -> None:
        self._output(text)

    def binding(self, agent: str) -> AgentBinding:
        if agent not in self._bindings:
            identity = agent_identity(self.assembly.config, agent)
            self._bindings[agent] = AgentBinding(
                name=agent, identity=identity, runner=self.assembly.harness.runner
            )
        return self._bindings[agent]

    def executor(self, mode: Mode) -> GateExecutor:
        """A TrialExecutor over a new gate run in the run store."""
        asm = self.assembly
        run = asm.store.create_run(
            NewRun(
                suite=asm.config.project.suite,
                kind=RunKind.GATE,
                agent=asm.factory.agent_id,
                model=asm.factory.model,
                provider=asm.factory.provider,
                simulated=asm.factory.simulated,
                config={"corpus": asm.factory.corpus, "mode": mode.value},
            )
        )
        return GateExecutor(
            asm.harness, asm.store, asm.cassettes, asm.factory, self.binding, run.run_id, mode
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ReportDeps:
    """What ``flightdeck.report.cli_entry.run_report(args, deps)`` receives."""

    config: Config
    paths: Paths
    store: SqliteRunStore


def report_deps(config_path: Path) -> ReportDeps:
    config = load_config(config_path)
    paths = Paths.of(config, config_path)
    return ReportDeps(config=config, paths=paths, store=run_store(paths))


# ---------------------------------------------------------------- serving and probes


def serve_asgi(app: ASGIApp, port: int) -> None:
    """Serve ``app`` on 127.0.0.1 until interrupted. Never on another interface."""
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    server.run()


def doctor_probe() -> Probe:
    return SystemProbe()


def write_json(path: Path, payload: object) -> None:
    """Results files: sorted keys, two-space indent, trailing newline, written atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(path.name + ".tmp")
    staging.write_text(json.dumps(payload, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    staging.replace(path)


__all__ = [
    "COMPONENTS",
    "Assembly",
    "ComponentUnavailableError",
    "GateDeps",
    "Paths",
    "ReportDeps",
    "Request",
    "assemble",
    "component",
    "load_config",
    "load_object",
    "write_json",
]
