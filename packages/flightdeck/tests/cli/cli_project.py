"""A throwaway project for CLI tests: a flightdeck.toml, fault plans, a suite package,
and every component in compose.COMPONENTS replaced by the runner's fakes.

The fake modules double as a record of the interfaces compose assumes of the
other packages: constructor keywords, factory signatures and return shapes.
"""

from __future__ import annotations

import asyncio
import sys
import types
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import fakes
import msgspec
import pytest

from flightdeck.cli import compose
from flightdeck.cli.compose import COMPONENTS
from flightdeck.contracts.config import RedactionConfig
from flightdeck.contracts.results import GateReport
from flightdeck.runner.plan import single_class_plans

CONFIG = """
[project]
suite = "fake_suite:SUITE"
cassettes = "cassettes"
results = "results"
site_data = "site/data"
fault_plans = "faultplans"
local_dir = ".local"

[providers.simulated]
kind = "simulated"
model = "simulated-v1"
concurrency = 8

[providers.hosted]
kind = "openai"
model = "hosted-model"
base_url = "http://127.0.0.1:9/v1"
api_key_env = "FLIGHTDECK_TEST_KEY"
concurrency = 2
limits = { requests_per_minute = 30, requests_per_day = 1000 }

[retention]
keep_runs_per_suite = 2
log_max_bytes = 4096
log_backups = 2

[redaction]
salt_file = "{salt}"
"""


@dataclass
class Finding:
    path: str
    rule: str


class StoppedListener:
    """A listener that is already done serving, as if interrupted at once."""

    url = "http://127.0.0.1:4321"

    def __init__(self) -> None:
        self.task: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self.task.set_result(None)

    async def aclose(self) -> None:
        return None


@dataclass
class Calls:
    """What the fake components were asked to do."""

    simulated: list[dict[str, object]] = field(default_factory=list)
    hosted: list[dict[str, object]] = field(default_factory=list)
    ledgers: list[dict[str, object]] = field(default_factory=list)
    proxy: list[object] = field(default_factory=list)
    http_proxy: list[object] = field(default_factory=list)
    gate: list[object] = field(default_factory=list)
    mutants: list[object] = field(default_factory=list)
    mutants_code: int = 0
    report: list[object] = field(default_factory=list)
    redactor: list[dict[str, object]] = field(default_factory=list)
    hosted_quota_after: int | None = None


class SaltStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    @classmethod
    def from_config(cls, config: RedactionConfig, repo_root: Path) -> SaltStore:
        return cls(repo_root / config.salt_file)

    def load(self) -> bytes:
        return b"salt"


def _scan(paths: Sequence[Path]) -> list[Finding]:
    files = [
        p for root in paths for p in sorted([root] if root.is_file() else root.rglob("*")) if p.is_file()
    ]
    return [Finding(str(p), "test-key-format") for p in files if fakes.SECRET in p.read_text()]


def _modules(  # noqa: C901 - one table of small fakes
    calls: Calls, stores: dict[Path, fakes.FakeCassetteStore]
) -> dict[str, dict[str, object]]:
    def cassette_store(root: Path) -> fakes.FakeCassetteStore:
        return stores.setdefault(root, fakes.FakeCassetteStore(root))

    def simulated(policy: object, **kw: object) -> fakes.FakeProvider:
        calls.simulated.append(kw)
        return fakes.FakeProvider()

    def hosted(
        *,
        name: str,
        config: object,
        client: object,
        quota: object,
        sleep: object,
        allowed_hosts: object,
        key_source: object,
    ) -> fakes.FakeProvider:
        calls.hosted.append({"name": name, "config": config, "quota": quota, "allowed_hosts": allowed_hosts})
        del client, sleep, key_source
        return fakes.FakeProvider(quota_after=calls.hosted_quota_after)

    def ledger(path: Path, limits: object, now: object) -> object:
        calls.ledgers.append({"path": path, "limits": limits})
        del now
        return object()

    class Redactor:
        @staticmethod
        def from_config(config: RedactionConfig, salt: bytes) -> fakes.FakeRedactor:
            calls.redactor.append({"config": config, "salt": salt})
            return fakes.FakeRedactor()

    async def run_proxy(options: object) -> int:
        calls.proxy.append(options)
        return 0

    async def run_http_proxy(options: Any) -> int:
        calls.http_proxy.append(options)
        await options.until(StoppedListener())
        return 0

    def run_gate(args: object, deps: object) -> int:
        calls.gate.append((args, deps))
        return 0

    def run_mutants(args: list[str], deps: Any) -> int:
        calls.mutants.append((args, deps))
        out = deps.repo_root / args[args.index("--out") + 1]
        out.parent.mkdir(parents=True, exist_ok=True)
        report = GateReport(
            tier=1, simulated=True, alpha=0.05, beta=0.2, min_effect=0.2, budget_trials=400,
            strategies=(), rows=(), command="flightdeck gate --mutants --tier 1",
        )  # fmt: skip
        out.write_bytes(msgspec.json.encode(report))
        deps.output("progress line")
        return calls.mutants_code

    def run_report(args: object, deps: object) -> int:
        calls.report.append(deps)
        return 0

    def kappa(a: Sequence[str], b: Sequence[str]) -> float:
        return sum(x == y for x, y in zip(a, b, strict=True)) / len(a)

    def load_plan(path: Path) -> fakes.LoadedPlan:
        return fakes.FakePlans().load(path.stem)

    return {
        "flightdeck_core.pipeline": {"Pipeline": fakes.FakePipeline, "NoopPolicyStage": fakes.NoopPolicy},
        "flightdeck_core.transports": {"memory_pair": fakes.memory_pair},
        "flightdeck_core.proxy": {
            "ProxySession": fakes.FakeProxy,
            "TransportUpstream": fakes.TransportUpstream,
        },
        "flightdeck_core.sdk_bridge": {"ClientTransport": lambda t: t, "serve": fakes.serve_tool},
        "flightdeck.cassette": {
            "FilesystemCassetteStore": cassette_store,
            "CassetteStages": lambda: fakes.FakeCassetteStage,
            "ReplayUpstream": fakes.ReplayUpstream,
            "NORMALISATION_RULES": "norm-test",
        },
        "flightdeck.redaction": {"Redactor": Redactor, "SaltStore": SaltStore, "RULESET_ID": "red-test"},
        "flightdeck.redaction.scanner": {"scan_paths": _scan},
        "flightdeck.session": {
            "LocalCoordinator": fakes.FakeCoordinator,
            "TrajectorySession": fakes.FakeSession,
        },
        "flightdeck.faults": {
            "load_plan": load_plan,
            "SeededSchedule": fakes.FakeSchedule,
            "FaultStage": fakes.FakeFaultStage,
            "ToolFaultRenderer": fakes.ToolRenderer,
            "ModelFaultRenderer": fakes.ModelRenderer,
        },
        "flightdeck.gateway": {
            "create_gateway_app": fakes.gateway_app,
            "ProviderUpstream": fakes.ProviderUpstream,
        },
        "flightdeck.providers": {
            "SimulatedProvider": simulated,
            "OpenAICompatibleProvider": hosted,
        },
        "flightdeck.quota": {"SqliteQuotaLedger": ledger},
        "flightdeck.proxy": {"run_proxy": run_proxy, "run_http_proxy": run_http_proxy},
        "flightdeck.gate.cli_entry": {"run_gate": run_gate, "run_mutants": run_mutants},
        "flightdeck.stats.agreement": {"cohen_kappa": kappa},
        "flightdeck.report.cli_entry": {"run_report": run_report},
    }


@dataclass
class Project:
    root: Path
    config: Path
    calls: Calls
    stores: dict[Path, fakes.FakeCassetteStore]

    def argv(self, *args: str) -> list[str]:
        return ["--config", str(self.config), *args]

    def store(self, name: str = "cassettes") -> fakes.FakeCassetteStore:
        return self.stores[self.root / name]


SUITE_INIT = "from fakes import FakeSuite\n\nSUITE = FakeSuite()\n"
AGENT_SOURCE = "def run() -> str:\n    return 'loop'\n"


def make_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    package = tmp_path / "src" / "fake_suite"
    (package / "agents").mkdir(parents=True)
    (package / "__init__.py").write_text(SUITE_INIT)
    (package / "agents" / "__init__.py").write_text("")
    (package / "agents" / "loop.py").write_text(AGENT_SOURCE)
    monkeypatch.syspath_prepend(str(tmp_path / "src"))
    for name in [m for m in sys.modules if m == "fake_suite" or m.startswith("fake_suite.")]:
        monkeypatch.delitem(sys.modules, name)

    plans = tmp_path / "faultplans"
    plans.mkdir()
    for plan in ("clean", "flaky", "mixed-10", "mixed-30", *single_class_plans()):
        (plans / f"{plan}.toml").write_text(f'id = "{plan}"\n')
    salt = tmp_path / "salt"
    config = tmp_path / "flightdeck.toml"
    config.write_text(CONFIG.replace("{salt}", str(salt)))

    calls, stores = Calls(), {}
    for module_name, attributes in _modules(calls, stores).items():
        module = types.ModuleType(module_name)
        for attribute, value in attributes.items():
            setattr(module, attribute, value)
        monkeypatch.setitem(sys.modules, module_name, module)
    assert {target.partition(":")[0] for target in COMPONENTS.values()} <= set(sys.modules)
    # The hosted provider and its ledger are constructed directly, with types checked.
    monkeypatch.setattr(
        compose, "OpenAICompatibleProvider", sys.modules["flightdeck.providers"].OpenAICompatibleProvider
    )
    monkeypatch.setattr(compose, "SqliteQuotaLedger", sys.modules["flightdeck.quota"].SqliteQuotaLedger)
    monkeypatch.setattr(compose, "make_http_client", lambda config: object())
    return Project(root=tmp_path, config=config, calls=calls, stores=stores)
