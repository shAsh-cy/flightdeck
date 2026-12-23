"""Composition root. The only place where adapters are constructed and wired.

Adapters from other packages are named in ``COMPONENTS`` and loaded by import
string, so each command needs only the packages it uses and the wiring is one
table to reconcile when packages change. Every factory here is small on purpose.
"""

from __future__ import annotations

import asyncio
import atexit
import importlib
import importlib.metadata
import importlib.util
import json
import logging
import os
import shutil
import subprocess
import tempfile
import tomllib
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Final, Protocol, cast

import msgspec
import uvicorn
from starlette.types import ASGIApp

from flightdeck.canonical.hashing import hash_value
from flightdeck.cassette import CassetteStages, ReplayUpstream
from flightdeck.cli.diffview import locate
from flightdeck.cli.doctor import Probe, SystemProbe
from flightdeck.cli.logs import configure_logging
from flightdeck.contracts.cassette import Manifest, Mode, TrialOutcome
from flightdeck.contracts.config import Config, GateConfig, ProviderConfig, RedactionConfig
from flightdeck.contracts.errors import ConfigError
from flightdeck.contracts.ports import (
    CassetteRef,
    CassetteStageFactory,
    CassetteStore,
    Clock,
    FaultSchedule,
    FaultScheduleFactory,
    IntervalLike,
    Provider,
    QuotaLedger,
    Suite,
    TaskLike,
    TrajectoryReader,
    TrajectoryWriter,
    TrialExecutor,
    TrialKey,
)
from flightdeck.contracts.results import ReplayFidelity
from flightdeck.faults import FaultStage, SeededSchedule, ToolFaultRenderer
from flightdeck.gate.cli_entry import Comparison
from flightdeck.gate.content_key import SuiteInputs, Tree
from flightdeck.gate.keys import gate_keys
from flightdeck.gate.masking import MaskingAudit
from flightdeck.gate.mutant_runner import SubprocessWorker, WorkerLauncher
from flightdeck.gate.mutants import Change, OverrideValue
from flightdeck.gate.scenario_trials import ScenarioTrial
from flightdeck.gate.settings import GateSettings
from flightdeck.gate.worker import WorkerSpec
from flightdeck.gateway import create_gateway_app
from flightdeck.providers import (
    KeySource,
    OpenAICompatibleProvider,
    Sampling,
    TrialProvider,
    make_http_client,
)
from flightdeck.proxy.http_main import HttpSessionFactory
from flightdeck.proxy.relay import ProxySessionFactory as RelaySessionFactory
from flightdeck.quota import SqliteQuotaLedger, WaitingProvider
from flightdeck.report.cassettes import cassette_dirs, read_manifest, read_steps
from flightdeck.report.evidence import ResultsDir
from flightdeck.report.reliability import StatsFns, TrialRow, fault_class, fault_fired
from flightdeck.report.scenarios import CURATED, ScenarioSpec
from flightdeck.runner.baseline import LiveBaseline, ModelIdentity, RecordedCorpus, corpus_name
from flightdeck.runner.batch import stored_trial
from flightdeck.runner.executor import AgentBinding, FrozenBaseline, GateExecutor, LiveRuns
from flightdeck.runner.harness import Harness, make_workers
from flightdeck.runner.hosted import HostSettings, ProcessHost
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
from flightdeck.runner.store import NewRun, RunKind, RunRow, RunState, SqliteRunStore
from flightdeck.runner.toolside import ToolSideParts, http_tool_sessions, tool_sessions
from flightdeck.runner.trial import ManifestInfo, TrialRunner, era_of
from flightdeck.session import FileDraftSpool, TrajectorySession
from flightdeck.stats.errors import ZeroCleanSuccessError
from flightdeck.stats.passk import pass_at_k_estimator, pass_hat_k_estimator
from flightdeck.stats.retention import RetentionCount, retention
from flightdeck_core.pipeline import NoopPolicyStage, Pipeline
from flightdeck_core.proxy import ProxySession as CoreProxySession
from flightdeck_core.proxy import TransportUpstream
from flightdeck_core.types import Channel, Interceptor, Redactor, Upstream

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
    "run_proxy": "flightdeck.proxy:run_proxy",
    "run_http_proxy": "flightdeck.proxy:run_http_proxy",
    # Statistics, the gate and reports, W8 and W9.
    "run_gate": "flightdeck.gate.cli_entry:run_gate",
    "run_mutants": "flightdeck.gate.cli_entry:run_mutants",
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
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"{path} is not valid TOML: {exc}") from exc
    except RecursionError:
        raise ConfigError(f"{path} nests too deeply") from None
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


TRIAL_CALIBRATION: Final = "seconds_per_trial"
JUDGE_CALIBRATION: Final = "seconds_per_judge_call"


def _calibration_sections(path: Path) -> dict[str, dict[str, float]] | None:
    if not path.is_file():
        return None
    try:
        return msgspec.json.decode(path.read_bytes(), type=dict[str, dict[str, float]])
    except msgspec.MsgspecError as exc:
        raise ConfigError(f"{path} is not a valid calibration file: {exc}") from exc


def load_calibration(path: Path, section: str = TRIAL_CALIBRATION) -> dict[str, float] | None:
    """``{"seconds_per_trial": {"<provider>": seconds}, "seconds_per_judge_call": {...}}``:
    one section of it, or None when the file is absent."""
    sections = _calibration_sections(path)
    return None if sections is None else sections.get(section, {})


def save_calibration(path: Path, provider: str, seconds: float, section: str = TRIAL_CALIBRATION) -> None:
    """Record ``provider``'s measured seconds in ``section``, keeping everything else."""
    sections = _calibration_sections(path) or {}
    known = sections.get(section, {})
    write_json(path, {**sections, section: {**known, provider: round(seconds, 4)}})


# ---------------------------------------------------------------- stores, suite, redaction


def run_store(paths: Paths) -> SqliteRunStore:
    return SqliteRunStore(paths.run_store)


def cassette_store(root: Path) -> CassetteStore:
    factory = cast(Callable[[Path], CassetteStore], component("cassette_store"))
    return factory(root)


def load_suite(config: Config) -> Suite:
    return cast(Suite, load_object(config.project.suite))


SOURCE_PACKAGES: Final = "SOURCE_PACKAGES"
"""Module attribute of an agent's package: the other packages whose code the agent runs."""


def load_agent(module: str, agent: str) -> ModuleType:
    """Import the agent's package, so an agent that cannot load (an optional extra that
    is not installed, say) is reported when it is looked up rather than by every trial."""
    try:
        return importlib.import_module(module)
    except ImportError as exc:
        raise ConfigError(f"agent {agent!r} cannot be loaded: {exc}") from exc


def source_root(name: str) -> Path | None:
    """The folder of package ``name`` (the file of a module), or None when it is not found."""
    try:
        spec = importlib.util.find_spec(name)
    except (ImportError, ValueError):
        return None
    if spec is None or spec.origin is None:
        return None
    origin = Path(spec.origin)
    return origin.parent if origin.name == "__init__.py" else origin


def declared_sources(module: ModuleType, agent: str) -> list[Path]:
    """The roots of the packages ``module`` names in ``SOURCE_PACKAGES``."""
    names = getattr(module, SOURCE_PACKAGES, ())
    if not isinstance(names, tuple | list) or not all(isinstance(n, str) for n in names):
        raise ConfigError(f"agent {agent!r}: {SOURCE_PACKAGES} must be a tuple of package names")
    roots = [(name, source_root(name)) for name in names]
    missing = [name for name, root in roots if root is None]
    if missing:
        raise ConfigError(f"agent {agent!r} names source packages that do not exist: {', '.join(missing)}")
    return [root for _, root in roots if root is not None]


def agent_sources(config: Config, agent: str) -> tuple[Path, list[Path]]:
    """The agent's own sources, ``<suite package>.agents.<agent>`` when that exists and
    otherwise the suite's whole top-level package, and the roots of the packages it
    declares in ``SOURCE_PACKAGES`` (code it runs from elsewhere, which its identity
    must cover too)."""
    top = config.project.suite.partition(":")[0].split(".")[0]
    own = f"{top}.agents.{agent}"
    root = source_root(own)
    if root is not None:
        return root, declared_sources(load_agent(own, agent), agent)
    root = source_root(top)
    if root is None:
        raise ConfigError(f"cannot find the sources of agent {agent!r}")
    return root, []


def agent_root(config: Config, agent: str) -> Path:
    return agent_sources(config, agent)[0]


def agent_identity(config: Config, agent: str) -> str:
    root, shared = agent_sources(config, agent)
    return code_identity(agent, root, shared)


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
    """One hosted provider for every trial; the quota ledger inside it bounds the run (I8).
    Each trial sends its own model seed, so repeated trials are separate samples."""

    def __init__(self, provider: Provider, chosen: ProviderConfig) -> None:
        self._provider = provider
        self._config = chosen

    def for_trial(self, coordinates: TrialCoordinates, plan_hash: str) -> Provider:  # noqa: ARG002 - the plan does not change the model
        sampling = Sampling.for_trial(self._config, run_seed=coordinates.seed, trial=coordinates.trial)
        return TrialProvider(self._provider, sampling, self._config.trial_timeout_s)


def quota_ledger(paths: Paths, name: str, chosen: ProviderConfig) -> QuotaLedger:
    """The ledger for the provider and model a run uses.

    Limits are keyed by (provider, model) because that is what the provider reserves
    against; keying by the chosen config keeps a --model override limited too. The
    wall clock is right here: provider quotas are real minutes and days.
    """
    limits = {(name, chosen.model): chosen.limits}
    paths.local.mkdir(parents=True, exist_ok=True)
    return SqliteQuotaLedger(paths.run_store, limits, now=lambda: datetime.now(UTC))


def provider_source(
    config: Config, paths: Paths, suite: Suite, name: str, chosen: ProviderConfig
) -> SimulatedProviders | SharedProvider:
    if chosen.kind == "simulated":
        return SimulatedProviders(suite, name, chosen)
    return SharedProvider(hosted_provider(config, paths, name, chosen), chosen)


def hosted_provider(config: Config, paths: Paths, name: str, chosen: ProviderConfig) -> Provider:
    """An OpenAI-compatible provider with its key, host allow-list and quota ledger. A
    per-minute limit is waited out; a daily one stops the run."""
    keys = KeySource(os.environ, paths.base)
    keys.load(chosen)  # a missing or misplaced key fails here, before any request
    provider = OpenAICompatibleProvider(
        name=name,
        config=chosen,
        client=make_http_client(chosen),
        quota=quota_ledger(paths, name, chosen),
        sleep=asyncio.sleep,
        allowed_hosts=config.gateway.allowed_upstream_hosts,
        key_source=keys,
    )
    return WaitingProvider(provider, asyncio.sleep)


def judge_config(config: Config, name: str, model: str | None) -> ProviderConfig:
    """The settings of the provider the judge asks. The simulated model does not read text."""
    chosen = provider_config(config, name, model)
    if chosen.kind == "simulated":
        raise ConfigError(f"provider {name!r} is simulated and cannot judge text; use a model provider")
    # The judge asks once per trajectory at its own temperature 0 and seed; the
    # temperature configured here is for trials.
    kept = {name: value for name, value in chosen.extra_body.items() if name != "temperature"}
    return msgspec.structs.replace(chosen, extra_body=kept)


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
        current = self.harness.runner
        return TrialRunner(
            current.parts, suite, self.cassettes, current.manifest_info, timeout_s=current.timeout_s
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
    overrides: dict[str, OverrideValue] = field(default_factory=dict)
    """Provider settings replaced for this command (a mutant's ``[change.overrides]``)."""


def overridden(chosen: ProviderConfig, overrides: Mapping[str, OverrideValue]) -> ProviderConfig:
    """``chosen`` with ``overrides`` applied, validated like the configuration file."""
    if not overrides:
        return chosen
    unknown = sorted(set(overrides) - set(chosen.__struct_fields__))
    if unknown:
        raise ConfigError(f"unknown provider setting in overrides: {', '.join(unknown)}")
    merged = {**msgspec.structs.asdict(chosen), **overrides}
    try:
        return msgspec.convert(merged, ProviderConfig, from_attributes=True)
    except msgspec.ValidationError as exc:
        raise ConfigError(f"invalid provider overrides: {exc}") from exc


MEMORY: Final = Path("/dev/shm")  # noqa: S108 - mkdtemp makes a private folder in it
"""Where Linux mounts a file system held in memory."""


def memory_folder(path: Path) -> Path | None:
    """``path`` when it can hold worker state. Every tool call commits a SQLite transaction
    to files nobody keeps, and on a disk a trial spent most of its time waiting for them
    to be flushed."""
    return path if path.is_dir() and os.access(path, os.W_OK | os.X_OK) else None


def worker_root(paths: Paths) -> Path:
    """A folder for this process's worker state, removed when the process exits.

    Tool servers keep their state in SQLite files under it. A shared folder let two
    Flightdeck processes on one machine (a gate and a mutant run) open the same files,
    which corrupted both runs' trials.
    """
    parent = memory_folder(MEMORY) or paths.workers
    parent.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix=f"flightdeck-p{os.getpid()}-", dir=parent))
    atexit.register(shutil.rmtree, root, ignore_errors=True)
    return root


def assemble(request: Request, cassettes: CassetteStore | None = None) -> Assembly:
    """Everything a trial-running command needs. ``cassettes`` replaces the store chosen
    by the request (the mutant worker routes candidate recordings elsewhere)."""
    config = load_config(request.config_path)
    paths = Paths.of(config, request.config_path)
    redact = redactor(config, paths.base)
    start_logging(config, paths, redact)
    suite = load_suite(config)
    chosen = overridden(provider_config(config, request.provider, request.model), request.overrides)
    parts = harness_parts(paths, redact, provider_source(config, paths, suite, request.provider, chosen))
    if cassettes is None:
        root = paths.experiment_cassettes if request.local_cassettes else paths.cassettes
        cassettes = cassette_store(root)
    runner = TrialRunner(parts, suite, cassettes, manifest_info(), timeout_s=chosen.trial_timeout_s)
    harness = Harness(runner, make_workers(request.workers, worker_root(paths), suite), chosen.concurrency)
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


def model_identity(factory: SpecFactory) -> ModelIdentity:
    return ModelIdentity(
        provider=factory.provider,
        provider_id=factory.recorded_provider,
        model=factory.model,
        simulated=factory.simulated,
    )


def baseline_corpus(config: Config, provider: str, model: str | None = None) -> tuple[str, ModelIdentity]:
    """The corpus a comparison with this provider and model reads its baseline from, and
    the model identity its recordings must have."""
    chosen = provider_config(config, provider, model)
    identity = ModelIdentity(
        provider=provider,
        provider_id=provider_identity(provider, chosen),
        model=chosen.model,
        simulated=chosen.kind == "simulated",
    )
    return corpus_name(identity, BASELINE_CORPUS), identity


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

    def comparison(self, mode: Mode, baseline: str, candidate: str) -> Comparison:
        """The baseline's outcomes come from the corpus when ``baseline`` recorded it,
        whatever the working tree now holds; the candidate is the working tree. A
        baseline without a recording runs live, but only against another agent:
        otherwise both sides would run the same code (docs/ADR/0019-gate-baseline.md)."""
        recorded = self._recorded(baseline)
        name = self.assembly.factory.corpus
        if not recorded.manifests and baseline == candidate:
            command = model_identity(self.assembly.factory).record_command(name)
            raise ConfigError(
                f"corpus {name!r} has no recording of {baseline!r} to compare its working tree with; "
                f"to record one from the baseline's code, run: {command}"
            )
        live = self.executor(mode, {BASELINE: baseline, CANDIDATE: candidate})
        executor: TrialExecutor = LiveBaseline(live)
        source = f"baseline: live trials of {baseline}, which has no recording in corpus {name}"
        if recorded.manifests:
            identity = recorded.recorder()
            executor = FrozenBaseline.from_trials(live, BASELINE, identity, recorded.stored(name))
            source = f"baseline: recorded corpus {name}, {identity}"
        return Comparison(executor=executor, baseline=BASELINE, candidate=CANDIDATE, source=source)

    def _recorded(self, baseline: str) -> RecordedCorpus:
        """What ``baseline`` recorded of this gate's keys, refused when it was made with
        another provider, model or model settings than this run asks for."""
        asm, gate = self.assembly, self.config
        keys = gate_keys(self.task_ids(), gate.fault_plans, seed=gate.seed, trials=gate.trials_per_key)
        corpus = RecordedCorpus.read(asm.cassettes, asm.factory.corpus).of_agent(baseline, frozenset(keys))
        corpus.require_model(model_identity(asm.factory))
        return corpus

    def executor(self, mode: Mode, names: Mapping[str, str] | None = None) -> GateExecutor:
        """A TrialExecutor over a new gate run in the run store. ``names`` maps the
        gate's names for the two sides to agents."""
        asm, agents = self.assembly, names or {}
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
            asm.harness,
            asm.store,
            asm.cassettes,
            asm.factory,
            lambda side: self.binding(agents.get(side, side)),
            run.run_id,
            mode,
        )


# ---------------------------------------------------------------- report

BASELINE_CORPUS: Final = "sim"
"""The recorded simulated corpus: the baseline of every simulated gate run, and what the
report reads. Another provider's baseline corpus is named by ``baseline_corpus``."""
MUTANT_CORPORA: Final = "mutants"
"""Candidate trajectories of mutant runs: ``cassettes/mutants/<change id>/...``. The
path has no strategy in it, so the three strategies of a change share one recording
per key (the simulated model and tool servers are deterministic, I7)."""
REPLAY_FIDELITY: Final = "replay-fidelity.json"


def results_commit(repo: Path, results: Path) -> str:
    """The last commit that changed ``results``, or "" outside a git checkout."""
    argv = ["git", "log", "-1", "--format=%H", "--", str(results)]
    try:
        done = subprocess.run(argv, cwd=repo, capture_output=True, text=True, check=False)  # noqa: S603
    except OSError:
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


@dataclass(frozen=True, slots=True)
class PairedRetention:
    """report.reliability.RetentionFn over flightdeck.stats.retention.

    The fault class keys the bootstrap stream, so cells resample independently."""

    seed: int

    def __call__(
        self, fault: Sequence[tuple[int, int]], clean: Sequence[tuple[int, int]], fault_class: str
    ) -> IntervalLike | None:
        counts = [
            RetentionCount(
                task=f"task-{i}", clean_passes=c[0], clean_trials=c[1], fault_passes=f[0], fault_trials=f[1]
            )
            for i, (f, c) in enumerate(zip(fault, clean, strict=True))
        ]
        try:
            return retention(counts, fault_class=fault_class, seed=self.seed).interval
        except ZeroCleanSuccessError:
            return None


def report_stats(seed: int) -> StatsFns:
    return StatsFns(
        pass_hat_k=pass_hat_k_estimator(seed).estimate,
        pass_at_k=pass_at_k_estimator(seed).estimate,
        retention=PairedRetention(seed),
    )


def corpus_row(directory: Path) -> TrialRow:
    """A recorded trajectory as a trial. Its steps are read only for a plan with one fault
    class, where they say whether the fault was injected."""
    manifest = read_manifest(directory)
    plan = manifest.fault_plan
    fired = None if fault_class(plan) is None else fault_fired(plan, read_steps(directory))
    return manifest_row(manifest, fired=fired)


def manifest_row(manifest: Manifest, *, fired: bool | None = None) -> TrialRow:
    outcome = manifest.outcome
    return TrialRow(
        task=manifest.task,
        fault_plan=manifest.fault_plan,
        verdict=outcome.verdict,
        model=manifest.model,
        # The manifest names the provider with its settings digest; series are per provider.
        provider=manifest.provider.partition("@")[0],
        simulated=manifest.simulated,
        duplicate_side_effect=outcome.duplicate_side_effect,
        false_confirmation=outcome.false_confirmation,
        policy_violation=outcome.policy_violation,
        fired=fired,
    )


class ExperimentLine(msgspec.Struct, frozen=True, kw_only=True):
    """One line of results/experiments/<id>-<model>.jsonl (runner.experiment.ResultsFile)."""

    provider: str
    model: str
    simulated: bool
    key: TrialKey
    outcome: TrialOutcome


def experiment_rows(path: Path) -> list[TrialRow]:
    rows = []
    for number, line in enumerate(path.read_bytes().splitlines(), start=1):
        try:
            item = msgspec.json.decode(line, type=ExperimentLine)
        except msgspec.DecodeError as exc:
            raise ConfigError(f"{path}:{number}: {exc}") from exc
        o = item.outcome
        rows.append(
            TrialRow(
                task=item.key.task,
                fault_plan=item.key.fault_plan,
                verdict=o.verdict,
                model=item.model,
                provider=item.provider,
                simulated=item.simulated,
                duplicate_side_effect=o.duplicate_side_effect,
                false_confirmation=o.false_confirmation,
                policy_violation=o.policy_violation,
            )
        )
    return rows


class ReportDeps:
    """report.cli_entry.ReportDeps over committed files only.

    The report must regenerate byte for byte in a fresh clone, which has no run store,
    so everything comes from cassettes/ and results/: the baseline corpus manifests,
    the experiment result lines, the mutant candidate recordings and replay fidelity.
    """

    def __init__(self, config: Config, paths: Paths) -> None:
        self._config = config
        self._paths = paths

    @property
    def repo_root(self) -> Path:
        return self._paths.base

    @property
    def results(self) -> ResultsDir:
        label = self._paths.results.relative_to(self._paths.base).as_posix()
        return ResultsDir(self._paths.results, label=label)

    @property
    def site_data_dir(self) -> Path:
        return self._paths.site_data

    @property
    def readme_path(self) -> Path:
        return self._paths.base / "README.md"

    @property
    def data_commit(self) -> str:
        return results_commit(self._paths.base, self._paths.results)

    @property
    def stats(self) -> StatsFns:
        return report_stats(self._config.gate.seed)

    @property
    def gate(self) -> GateConfig:
        return self._config.gate

    @property
    def baseline_root(self) -> Path:
        return self._paths.cassettes / BASELINE_CORPUS

    def trial_rows(self) -> list[TrialRow]:
        """The baseline corpus (errored trials included; the report excludes and counts
        them) and every E4 result line, in path order."""
        rows = [corpus_row(directory) for directory in cassette_dirs(self.baseline_root)]
        for path in sorted((self._paths.results / "experiments").glob("*.jsonl")):
            rows += experiment_rows(path)
        return rows

    def scenario_roots(self, spec: ScenarioSpec) -> tuple[Path, Path] | None:
        if spec.mutant is None:
            # An unchanged agent's strict replay reproduces the recording itself, so the
            # pair is the recording with itself, shown only once replay fidelity says so.
            return (self.baseline_root, self.baseline_root) if self._replay_verified() else None
        candidate = self._paths.cassettes / MUTANT_CORPORA / spec.mutant
        return (self.baseline_root, candidate) if candidate.is_dir() else None

    def _replay_verified(self) -> bool:
        fidelity = self.results.load(REPLAY_FIDELITY, ReplayFidelity)
        if fidelity is None:
            return False
        return fidelity.replayed > 0 and fidelity.matched == fidelity.replayed and not fidelity.mismatches

    def label_corpus(self) -> list[Path]:
        return list(cassette_dirs(self.baseline_root))


def report_deps(config_path: Path) -> ReportDeps:
    config = load_config(config_path)
    return ReportDeps(config, Paths.of(config, config_path))


def curated_scenarios() -> dict[str, str]:
    """Change id to the curated scenario its run is drawn from."""
    return {spec.mutant: spec.id for spec in CURATED if spec.mutant is not None}


# ---------------------------------------------------------------- the mutant suite

MUTANT_WORKER_FACTORY: Final = "flightdeck.cli.compose:mutant_worker_factory"
CONFIG_ENV: Final = "FLIGHTDECK_CONFIG"
PROVIDER_ENV: Final = "FLIGHTDECK_PROVIDER"
WORKERS_ENV: Final = "FLIGHTDECK_WORKERS"
RECORDINGS_ENV: Final = "FLIGHTDECK_MUTANT_RECORDINGS"
BASELINE: Final = "baseline"
CANDIDATE: Final = "candidate"


def mutant_recordings(paths: Paths, tier: int) -> Path:
    """Tier 1 recordings are published for scenarios; a real model's stay machine-local."""
    return (
        paths.cassettes / MUTANT_CORPORA if tier == 1 else paths.experiment_cassettes / f"mutants-tier{tier}"
    )


def suite_inputs(config: Config, paths: Paths, provider: str, chosen: ProviderConfig) -> SuiteInputs:
    """What a mutant row depends on besides the changes. ``flightdeck.report`` is left out:
    the layer contract keeps the gate and everything below it from importing it."""
    corpus, _ = baseline_corpus(config, provider)
    trees = {
        "subjects": Tree(paths.base / "subjects" / "src"),
        "flightdeck_core": Tree(package_root("flightdeck_core")),
        "flightdeck": Tree(package_root("flightdeck"), exclude=frozenset({"report"})),
        "fault_plans": Tree(paths.fault_plans),
        "baseline": Tree(paths.cassettes / corpus, pattern="*/*/*/*/manifest.json"),
    }
    settings: dict[str, object] = {
        "gate": msgspec.to_builtins(config.gate),
        "provider": provider_identity(provider, chosen),
        "trial_timeout_s": chosen.trial_timeout_s,
    }
    return SuiteInputs(trees=trees, files={"uv.lock": paths.base / "uv.lock"}, settings=settings)


def package_root(name: str) -> Path:
    root = source_root(name)
    if root is None:
        raise ConfigError(f"cannot find the sources of {name}")
    return root


class MutantDeps:
    """What ``flightdeck.gate.cli_entry.run_mutants(args, deps)`` receives (its MutantDeps).

    Each (change, strategy) runs in a worker subprocess that imports the patched copy
    of subjects/ and builds its gate with ``mutant_worker_factory``; the configuration
    file, provider, worker count and the folder for the candidates' recordings travel in
    the environment.
    """

    def __init__(
        self,
        config_path: Path,
        config: Config,
        provider: str,
        workers: int,
        recordings: Path,
        output: Callable[[str], None],
    ) -> None:
        self._config_path = config_path.resolve()
        self._config = config
        self._provider = provider
        self._workers = workers
        self._recordings = recordings
        self._output = output

    @property
    def config(self) -> GateConfig:
        return self._config.gate

    @property
    def simulated(self) -> bool:
        return provider_config(self._config, self._provider, None).kind == "simulated"

    @property
    def repo_root(self) -> Path:
        return self._config_path.parent

    @property
    def launcher(self) -> WorkerLauncher:
        env = {
            CONFIG_ENV: str(self._config_path),
            PROVIDER_ENV: self._provider,
            WORKERS_ENV: str(self._workers),
            RECORDINGS_ENV: str(self._recordings),
        }
        return SubprocessWorker(extra_env=env)

    @property
    def inputs(self) -> SuiteInputs:
        chosen = provider_config(self._config, self._provider, None)
        return suite_inputs(self._config, Paths.of(self._config, self._config_path), self._provider, chosen)

    def discard(self, changes: Sequence[Change]) -> None:
        for change in changes:
            shutil.rmtree(self._recordings / change.id, ignore_errors=True)

    def scenario_trials(self) -> list[ScenarioTrial]:
        """The scenario trials of the change's recordings, under the gate's seed."""
        store = cassette_store(self._recordings)
        subjects = {task.id: task.subject for task in load_suite(self._config).tasks()}
        trials = []
        for spec in CURATED:
            if spec.mutant is None or spec.trial is None or spec.fault_plan is None:
                continue
            task, trial = spec.trial
            key = TrialKey(task=task, fault_plan=spec.fault_plan, seed=self.config.seed, trial=trial)
            ref = CassetteRef(
                corpus=spec.mutant, subject=subjects[task], task=task, fault_plan=key.fault_plan,
                seed=key.seed, trial=key.trial,
            )  # fmt: skip
            trials.append(
                ScenarioTrial(scenario=spec.id, change=spec.mutant, key=key, recorded=store.exists(ref))
            )
        return trials

    @property
    def worker_factory(self) -> str:
        return MUTANT_WORKER_FACTORY

    @property
    def scenarios(self) -> Mapping[str, str]:
        return curated_scenarios()

    def output(self, text: str) -> None:
        self._output(text)


@dataclass(frozen=True, slots=True, kw_only=True)
class MutantWorkerDeps:
    """flightdeck.gate.worker.WorkerDeps."""

    executor: TrialExecutor
    settings: GateSettings
    baseline: str
    candidate: str
    keys: Sequence[TrialKey]
    masking: MaskingAudit | None


class RoutedCassettes:
    """A CassetteStore that keeps some corpora under other roots.

    The candidate replays from the baseline corpus and writes its live trajectories to
    ``cassettes/mutants/<change id>``; both go through one store."""

    def __init__(self, default: CassetteStore, routes: Mapping[str, CassetteStore]) -> None:
        self._default = default
        self._routes = dict(routes)

    def _store(self, corpus: str) -> CassetteStore:
        return self._routes.get(corpus, self._default)

    def writer(self, ref: CassetteRef) -> TrajectoryWriter:
        return self._store(ref.corpus).writer(ref)

    def reader(self, ref: CassetteRef) -> TrajectoryReader:
        return self._store(ref.corpus).reader(ref)

    def exists(self, ref: CassetteRef) -> bool:
        return self._store(ref.corpus).exists(ref)

    def refs(self, corpus: str) -> Iterator[CassetteRef]:
        return self._store(corpus).refs(corpus)

    def gc(self, corpus: str) -> int:
        return self._store(corpus).gc(corpus)


def environment(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if not value:
        raise ConfigError(f"the gate worker needs {name} in its environment")
    return value


def baseline_run(store: SqliteRunStore, corpus: str) -> RunRow:
    """The latest run that recorded ``corpus`` as the baseline."""
    runs = [r for r in store.runs() if r.baseline and json.loads(r.config_json).get("corpus") == corpus]
    if not runs:
        raise ConfigError(f"no baseline run of corpus {corpus!r} in the run store; run make corpus")
    return max(runs, key=lambda r: r.seq)


def ensure_baseline(config: Config, config_path: Path, provider: str = "simulated") -> RunRow:
    """The baseline run the mutant suite reads for ``provider``, matching its corpus.

    The corpus is the baseline and the run store a copy of it, so a store without the
    run (a fresh clone) or with an older recording of it gets the manifests imported.
    Every manifest carries the trial's key, agent, outcome and trajectory hash, which is
    all the gate reads from a baseline run. A corpus of another provider, model or model
    settings is refused. Called once in the parent process, before any worker starts.
    """
    paths = Paths.of(config, config_path)
    name, model = baseline_corpus(config, provider)
    corpus = RecordedCorpus.read(cassette_store(paths.cassettes), name)
    if not corpus.manifests:
        command = model.record_command(name)
        raise ConfigError(f"no recorded trajectories in corpus {name!r}; to record them, run: {command}")
    corpus.require_model(model)
    paths.local.mkdir(parents=True, exist_ok=True)
    with SqliteRunStore(paths.run_store) as store:
        current = matching_run(store, corpus)
        return _import_baseline(store, corpus, config.project.suite) if current is None else current


def matching_run(store: SqliteRunStore, corpus: RecordedCorpus) -> RunRow | None:
    """The stored baseline run of ``corpus``, when it still holds what the corpus does."""
    try:
        run = baseline_run(store, corpus.name)
    except ConfigError:
        return None
    hashes = {trial.key: trial.trajectory_hash for trial in store.trials(run.run_id)}
    same = all(hashes.get(key) == m.trajectory_hash for key, m in corpus.manifests.items())
    return run if same else None


def _import_baseline(store: SqliteRunStore, corpus: RecordedCorpus, suite: str) -> RunRow:
    first = next(iter(corpus.manifests.values()))
    run = store.create_run(
        NewRun(
            suite=suite,
            kind=RunKind.RECORD,
            agent=first.agent,
            model=first.model,
            provider=first.provider,
            simulated=first.simulated,
            config={"command": "record", "corpus": corpus.name, "scope": "all", "source": "manifests"},
        )
    )
    with store.transaction():
        for trial in corpus.stored(run.run_id).values():
            store.record_trial(trial)
        store.mark_baseline(run.run_id)
        store.set_status(run.run_id, RunState.COMPLETE)
    return store.run(run.run_id)


def candidate_identity(code: str, overrides: Mapping[str, object]) -> str:
    """The code identity, marked with the overrides when there are any: a configuration-only
    change has the baseline's code and must not share its name in the run store."""
    return f"{code}-o{hash_value(dict(overrides))[:8]}" if overrides else code


def worker_request(spec: WorkerSpec) -> Request:
    overrides = {str(k): cast(OverrideValue, v) for k, v in spec.overrides.items()}
    config_path = Path(environment(CONFIG_ENV))
    provider = environment(PROVIDER_ENV, "simulated")
    # The change's overrides apply to the candidate only, so they do not name the corpus.
    corpus, _ = baseline_corpus(load_config(config_path), provider)
    return Request(
        config_path=config_path,
        provider=provider,
        workers=int(environment(WORKERS_ENV, "4")),
        corpus=corpus,
        overrides=overrides,
    )


def audit_corpus(change: str) -> str:
    return f"{change}-audit"


def mutant_cassettes(request: Request, change: str) -> CassetteStore:
    """Candidate recordings under ``<recordings>/<change>``: ``cassettes/mutants`` for the
    suite, published for scenarios, and a machine-local folder for a sample of it.
    Masking-audit recordings repeat the baseline when nothing is masked, so they stay
    machine-local under ``<local_dir>/cassettes/mutant-audits``."""
    config = load_config(request.config_path)
    paths = Paths.of(config, request.config_path)
    recordings = environment(RECORDINGS_ENV, str(paths.cassettes / MUTANT_CORPORA))
    routes = {
        change: cassette_store(Path(recordings)),
        audit_corpus(change): cassette_store(paths.experiment_cassettes / "mutant-audits"),
    }
    return RoutedCassettes(cassette_store(paths.cassettes), routes)


def mutant_worker_factory(spec: WorkerSpec) -> MutantWorkerDeps:
    """The gate for one change and strategy, in the worker process that imported the
    patched agent. Baseline outcomes come only from the baseline corpus's run; the
    candidate runs replay-then-live against that corpus and records into
    ``cassettes/mutants/<change id>``."""
    request = worker_request(spec)
    asm = assemble(request, mutant_cassettes(request, spec.change))
    base = baseline_run(asm.store, request.corpus)
    identity = candidate_identity(asm.factory.agent_id, request.overrides)
    factory = asm.factory.for_agent(asm.factory.agent, identity)
    run = asm.store.create_run(_gate_run(asm, identity, spec, base))
    agents = {
        BASELINE: AgentBinding(name=asm.factory.agent, identity=base.agent, runner=asm.harness.runner),
        CANDIDATE: AgentBinding(name=asm.factory.agent, identity=identity, runner=asm.harness.runner),
    }

    def executor(mode: Mode, branch: str) -> GateExecutor:
        branched = factory.with_branch(branch)
        return GateExecutor(
            asm.harness, asm.store, asm.cassettes, branched, agents.__getitem__, run.run_id, mode
        )

    gate = asm.config.gate
    live = executor(Mode.REPLAY_THEN_LIVE, spec.change)
    return MutantWorkerDeps(
        executor=FrozenBaseline.from_run(live, BASELINE, asm.store, base.run_id),
        settings=GateSettings.from_config(gate, mode=Mode.REPLAY_THEN_LIVE, simulated=factory.simulated),
        baseline=BASELINE,
        candidate=CANDIDATE,
        keys=gate_keys(sorted(factory.tasks), gate.fault_plans, seed=gate.seed, trials=gate.trials_per_key),
        masking=MaskingAudit(LiveRuns(executor(Mode.RECORD, audit_corpus(spec.change)))),
    )


def _gate_run(asm: Assembly, identity: str, spec: WorkerSpec, base: RunRow) -> NewRun:
    config: dict[str, object] = {
        "change": spec.change,
        "strategy": None if spec.strategy is None else spec.strategy.value,
        "baseline_run": base.run_id,
        "candidate_corpus": f"{MUTANT_CORPORA}/{spec.change}",
    }
    return NewRun(
        suite=asm.config.project.suite,
        kind=RunKind.GATE,
        agent=identity,
        model=asm.factory.model,
        provider=asm.factory.provider,
        simulated=asm.factory.simulated,
        config=config,
    )


# ---------------------------------------------------------------- serving and probes


# Process mode (docs/ADR/0003-execution-modes.md): the gateway hosts one trajectory and
# each `flightdeck proxy` runs the tool pipeline beside its server. The adapters are
# the real classes, so a signature change fails type checking here.


def tool_side_parts(config_path: Path) -> ToolSideParts:
    """The proxy's tool pipeline parts, from the same configuration (and so the same
    redaction salt and fault plans) as the gateway's."""
    config = load_config(config_path)
    paths = Paths.of(config, config_path)
    redact = redactor(config, paths.base)
    start_logging(config, paths, redact)
    tasks = {task.id: task for task in load_suite(config).tasks()}
    return ToolSideParts(
        pipeline=Pipeline,
        transport_upstream=TransportUpstream,
        proxy=CoreProxySession,
        session=TrajectorySession,
        noop_policy=NoopPolicyStage(),
        cassette_stage=CassetteStages(),
        replay_upstream=ReplayUpstream,
        fault_stage=seeded_fault_stage,
        schedule=SeededSchedule,
        tool_renderer=ToolFaultRenderer,
        redactor=redact,
        plans=DirectoryPlans(paths.fault_plans),
        spool=FileDraftSpool,
        reader_at=reader_at,
        era_of_task=lambda task_id: era_of(task_of(tasks, task_id).era),
    )


def seeded_fault_stage(
    schedule: FaultSchedule, clock: Clock, channel: Channel, eligible: frozenset[str]
) -> FaultStage:
    """FaultStage needs a schedule that also says how fired rules persist, which
    SeededSchedule (the only schedule composed here) does; the port names the narrower
    FaultSchedule, so the type is checked here rather than cast."""
    if not isinstance(schedule, SeededSchedule):
        raise ConfigError(f"the fault stage needs a SeededSchedule, not {type(schedule).__name__}")
    return FaultStage(schedule, clock, channel, eligible)


def proxy_sessions(config_path: Path) -> RelaySessionFactory:
    """The stdio proxy's session factory; the parts are built once the proxy has joined."""
    return tool_sessions(lambda: tool_side_parts(config_path))


def http_proxy_sessions(config_path: Path) -> HttpSessionFactory:
    """The Streamable HTTP proxy's session factory, built like the stdio proxy's."""
    return http_tool_sessions(lambda: tool_side_parts(config_path))


def task_of(tasks: Mapping[str, TaskLike], task_id: str) -> TaskLike:
    try:
        return tasks[task_id]
    except KeyError:
        raise ConfigError(f"the suite has no task {task_id!r}") from None


def reader_at(directory: Path) -> TrajectoryReader:
    """The recording in a cassette directory, wherever its store root is."""
    root, ref = locate(directory)
    return cassette_store(root).reader(ref)


def process_host(asm: Assembly, run_id: str) -> ProcessHost:
    """The gateway's host for process-mode trajectories, storing each result under ``run_id``."""
    settings = HostSettings(
        cassette_root=asm.paths.cassettes,
        work_root=asm.paths.local / "process",
        fault_plans=asm.paths.fault_plans,
        manifest_info=asm.harness.runner.manifest_info,
    )
    return ProcessHost(
        asm.harness.runner.parts,
        asm.suite,
        asm.cassettes,
        settings,
        on_result=lambda result: asm.store.record_trial(stored_trial(run_id, result)),
    )


def hosted_gateway(host: ProcessHost) -> ASGIApp:
    return create_gateway_app(host)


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
    "MutantDeps",
    "Paths",
    "ReportDeps",
    "Request",
    "assemble",
    "component",
    "load_config",
    "load_object",
    "mutant_worker_factory",
    "write_json",
]
