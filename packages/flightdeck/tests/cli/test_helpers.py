"""The CLI's helpers: escaping, logs, the UI server, doctor, labels, diffs and compose."""

from __future__ import annotations

import json
import logging
import sys
import unicodedata
from collections.abc import Sequence
from pathlib import Path

import httpx
import pytest
from fakes import SECRET, FakeRedactor
from hypothesis import given
from hypothesis import strategies as st

from flightdeck.cli import compose
from flightdeck.cli.diffview import body_preview, locate
from flightdeck.cli.doctor import (
    SystemProbe,
    check_chromium,
    check_llama_server,
    check_model,
    check_node,
    check_python,
    check_salt,
    check_uv,
    run_checks,
)
from flightdeck.cli.escape import escape_control
from flightdeck.cli.labels import Label, normalise, read_labels
from flightdeck.cli.logs import LOG_NAME, configure_logging
from flightdeck.cli.uiserve import StaticSite, csp_of
from flightdeck.contracts.cassette import Body, Message
from flightdeck.contracts.config import Config, Limits, ProjectConfig, ProviderConfig, RetentionConfig
from flightdeck.contracts.errors import ConfigError, InputLimitError, QuotaExhaustedError
from flightdeck.contracts.ports import CassetteRef
from flightdeck.providers import TrialProvider
from flightdeck.quota import WaitingProvider
from flightdeck.runner.identity import code_identity
from flightdeck_core.types import FrameKind
from flightdeck_subjects.suite import SUITE

REPO = Path(__file__).resolve().parents[4]

# ---------------------------------------------------------------- escaping


def test_control_characters_are_escaped() -> None:
    hostile = "ok\x1b[31mred\x07\r\nnext" + chr(0x202E) + "dir" + chr(0x2028) + "\\"
    assert escape_control(hostile) == "ok\\x1b[31mred\\x07\\x0d\\x0anext\\u202edir\\u2028\\\\"
    assert escape_control("plain text, unicode é") == "plain text, unicode é"


@given(st.text())
def test_escaped_text_has_no_control_characters(text: str) -> None:
    assert all(unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp") for c in escape_control(text))


# ---------------------------------------------------------------- logs


def test_logs_rotate_and_redact_messages_and_tracebacks(tmp_path: Path) -> None:
    retention = RetentionConfig(log_max_bytes=300, log_backups=2)
    first = configure_logging(tmp_path, retention, FakeRedactor())
    handler = configure_logging(tmp_path, retention, FakeRedactor())
    log = logging.getLogger("flightdeck.helpers")
    try:
        assert first not in logging.getLogger("flightdeck").handlers
        for i in range(20):
            log.warning("line %d carries %s", i, SECRET)
        try:
            raise RuntimeError(SECRET)
        except RuntimeError:
            log.exception("failed")
    finally:
        logging.getLogger("flightdeck").removeHandler(handler)
        handler.close()
    assert sorted(p.name for p in tmp_path.iterdir()) == [LOG_NAME, f"{LOG_NAME}.1", f"{LOG_NAME}.2"]
    text = "".join(p.read_text() for p in tmp_path.iterdir())
    assert SECRET not in text
    assert "RuntimeError: <redacted>" in text


# ---------------------------------------------------------------- UI server


@pytest.fixture
def site(tmp_path: Path) -> StaticSite:
    dist, data = tmp_path / "dist", tmp_path / "data"
    (dist / "assets").mkdir(parents=True)
    data.mkdir()
    (dist / "index.html").write_text((REPO / "ui" / "index.html").read_text())
    (dist / "assets" / "app.js").write_text("console.log(1)")
    (dist / "assets" / "font.bin").write_bytes(b"\0")
    (dist / ".env").write_text("SECRET=1")
    (data / "meta.json").write_text("{}")
    (tmp_path / "outside.txt").write_text("private")
    (dist / "link.txt").symlink_to(tmp_path / "outside.txt")
    return StaticSite(dist, data)


async def fetch(site: StaticSite, path: str, method: str = "GET") -> httpx.Response:
    transport = httpx.ASGITransport(app=site.app())
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        return await client.request(method, path)


async def test_ui_serves_files_with_types_and_the_page_policy(site: StaticSite) -> None:
    index = await fetch(site, "/")
    assert index.status_code == 200
    assert index.headers["content-type"] == "text/html; charset=utf-8"
    policy = index.headers["content-security-policy"]
    assert policy.startswith("default-src 'self'; script-src 'self';")
    assert policy.endswith("form-action 'none'")
    assert index.headers["x-content-type-options"] == "nosniff"
    script = await fetch(site, "/assets/app.js")
    assert script.headers["content-type"] == "text/javascript; charset=utf-8"
    data = await fetch(site, "/data/meta.json")
    assert (data.status_code, data.headers["content-type"]) == (200, "application/json")
    other = await fetch(site, "/assets/font.bin")
    assert other.headers["content-type"] == "application/octet-stream"
    head = await fetch(site, "/assets/app.js", "HEAD")
    assert (head.status_code, head.content) == (200, b"")


@pytest.mark.parametrize(
    "path",
    [
        "/../outside.txt",
        "/%2e%2e/outside.txt",
        "/data/../dist/index.html",
        "/.env",
        "/assets/",
        "/data",
        "/nope",
        "/link.txt",
        "/assets/..%2f..%2foutside.txt",
        "/assets/%5c..%5coutside.txt",
    ],
)
async def test_ui_refuses_traversal_hidden_and_missing_files(site: StaticSite, path: str) -> None:
    response = await fetch(site, path)
    assert response.status_code == 404
    assert "content-security-policy" in response.headers


async def test_ui_is_read_only(site: StaticSite) -> None:
    assert (await fetch(site, "/index.html", "POST")).status_code == 405


def test_ui_needs_a_built_page_with_a_policy(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="no built UI"):
        StaticSite(tmp_path, tmp_path)
    with pytest.raises(ConfigError, match="Content-Security-Policy"):
        csp_of("<html></html>")
    assert csp_of('<meta http-equiv="Content-Security-Policy"\n content="a \'self\';\n  b">') == "a 'self'; b"


# ---------------------------------------------------------------- doctor


class Probe:
    def __init__(
        self, home: Path, tools: dict[str, str], outputs: dict[str, str], python: tuple[int, int]
    ) -> None:
        self._home = home
        self._tools = tools
        self._outputs = outputs
        self._python = python

    @property
    def home(self) -> Path:
        return self._home

    def which(self, name: str) -> str | None:
        return self._tools.get(name)

    def output(self, argv: Sequence[str]) -> str | None:
        return self._outputs.get(argv[0])

    def python(self) -> tuple[int, int]:
        return self._python


def test_doctor_on_a_bare_machine_prints_every_fix(tmp_path: Path) -> None:
    probe = Probe(tmp_path, {}, {}, (3, 12))
    findings = run_checks(probe, tmp_path / "salt")
    assert [f.name for f in findings if not f.ok] == [
        "uv",
        "python",
        "node",
        "llama-server",
        "local model",
        "playwright chromium",
        "redaction salt",
    ]
    assert all(f.fix for f in findings)
    assert "releases/download/b13525/" in check_llama_server(probe).fix
    # The Ubuntu CPU build is published as a tarball only (docs/ADR/0001-versions.md).
    assert "llama-b13525-bin-ubuntu-x64.tar.gz" in check_llama_server(probe).fix
    assert "tar -xzf" in check_llama_server(probe).fix
    assert "Qwen3.5-4B-Q4_K_M.gguf" in check_model(probe).fix


def test_doctor_on_a_prepared_machine(tmp_path: Path) -> None:
    for folder, name in (
        (".local/bin", "uv"),
        (".local/opt/llama.cpp/build/bin", "llama-server"),
        (".local/share/flightdeck/models", "Qwen3.5-4B-Q4_K_M.gguf"),
    ):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / name).write_text("")
    (tmp_path / ".cache/ms-playwright/chromium-1200").mkdir(parents=True)
    salt = tmp_path / "salt"
    salt.write_text("x")
    salt.chmod(0o600)
    probe = Probe(tmp_path, {"node": "/bin/node"}, {"node": "v22.3.0"}, (3, 13))
    assert all(f.ok for f in run_checks(probe, salt))
    assert check_uv(Probe(tmp_path, {"uv": "/usr/bin/uv"}, {}, (3, 13))).detail == "/usr/bin/uv"


def test_doctor_details(tmp_path: Path) -> None:
    assert not check_node(Probe(tmp_path, {"node": "n"}, {"node": "v18.1.0"}, (3, 13))).ok
    assert not check_node(Probe(tmp_path, {"node": "n"}, {"node": "weird"}, (3, 13))).ok
    assert check_python(Probe(tmp_path, {}, {}, (3, 13))).detail == "3.13"
    assert not check_chromium(Probe(tmp_path, {}, {}, (3, 13))).ok
    salt = tmp_path / "salt"
    salt.write_text("x")
    salt.chmod(0o644)
    loose = check_salt(salt)
    assert not loose.ok
    assert loose.fix == f"chmod 600 {salt}"


def test_system_probe_answers_without_failing() -> None:
    probe = SystemProbe()
    assert probe.python() == sys.version_info[:2]
    assert probe.home == Path.home()
    assert probe.output(["/nonexistent/binary"]) is None
    assert probe.output(["false"]) is None
    assert probe.output(["true"]) == ""
    assert probe.which("definitely-not-installed-tool") is None


# ---------------------------------------------------------------- labels

TID = "a" * 64


def test_labels_are_validated(tmp_path: Path) -> None:
    path = tmp_path / "labels.json"
    with pytest.raises(ConfigError, match="no labels file"):
        read_labels(path)
    path.write_text("{not json")
    with pytest.raises(ConfigError):
        read_labels(path)
    path.write_text(json.dumps([{"trajectory_id": "x", "label": "pass"}]))
    with pytest.raises(ConfigError, match="not a trajectory hash"):
        read_labels(path)
    path.write_text(json.dumps([{"trajectory_id": TID, "label": "pass", "extra": 1}]))
    with pytest.raises(ConfigError):
        read_labels(path)
    path.write_bytes(b" " * (5 * 1024 * 1024 + 1))
    with pytest.raises(InputLimitError):
        read_labels(path)


def test_label_normalisation_accepts_only_the_offered_values() -> None:
    same = [Label(trajectory_id=TID, label="pass"), Label(trajectory_id=TID.upper(), label=" Pass ")]
    assert normalise(same) == [Label(trajectory_id=TID, label="pass")]
    with pytest.raises(ConfigError, match="conflicting"):
        normalise([Label(trajectory_id=TID, label="pass"), Label(trajectory_id=TID, label="fail")])
    with pytest.raises(ConfigError, match=r"is not one of pass, fail"):
        normalise([Label(trajectory_id=TID, label="good")])


# ---------------------------------------------------------------- diff helpers


def test_body_previews_are_escaped_and_bounded() -> None:
    def message(body: Body) -> Message:
        return Message(kind=FrameKind.REQUEST, body=body)

    assert body_preview(None) == "(no response)"
    assert body_preview(message(Body(size=3, b64="AAAA"))) == "(binary body, 3 bytes)"
    assert body_preview(message(Body(size=3, text="a\x1bb"))) == "a\\x1bb"
    assert body_preview(message(Body(size=999, text="x" * 999))).endswith("x...")


def test_locate_splits_root_and_ref(tmp_path: Path) -> None:
    leaf = tmp_path / "cassettes" / "sim" / "refunds" / "refunds-01" / "clean" / "s20261219-t3"
    root, ref = locate(leaf)
    assert root == (tmp_path / "cassettes").resolve()
    assert (ref.corpus, ref.subject, ref.task, ref.fault_plan, ref.seed, ref.trial) == (
        "sim",
        "refunds",
        "refunds-01",
        "clean",
        20261219,
        3,
    )
    with pytest.raises(ConfigError):
        locate(Path("/s1-t1"))


# ---------------------------------------------------------------- compose


def test_config_errors_name_the_file(tmp_path: Path) -> None:
    path = tmp_path / "flightdeck.toml"
    with pytest.raises(ConfigError, match="no configuration file"):
        compose.load_config(path)
    path.write_text("[project\n")
    with pytest.raises(ConfigError, match="not valid TOML"):
        compose.load_config(path)
    path.write_text('[gateway]\nhost = "0.0.0.0"\n')
    with pytest.raises(ConfigError, match=r"flightdeck\.toml"):
        compose.load_config(path)
    path.write_bytes(b'[project]\nname = "\xff"\n')
    with pytest.raises(ConfigError, match="not valid TOML"):
        compose.load_config(path)
    path.write_text("x = " + "[" * 5000 + "]" * 5000 + "\n")
    with pytest.raises(ConfigError, match="nests too deeply"):
        compose.load_config(path)


def test_the_repository_configuration_loads() -> None:
    config = compose.load_config(REPO / "flightdeck.toml")
    assert config.gateway.host == "127.0.0.1"
    assert "simulated" in config.providers


def test_paths_resolve_against_the_config_folder(tmp_path: Path) -> None:
    paths = compose.Paths.of(Config(), tmp_path / "flightdeck.toml")
    assert paths.run_store == tmp_path / ".flightdeck-local" / "runs.sqlite"
    assert paths.calibration == tmp_path / ".flightdeck-local" / "calibration.json"
    assert paths.experiment_cassettes == tmp_path / ".flightdeck-local" / "cassettes"


def test_the_quota_ledger_limits_the_chosen_provider_and_model(tmp_path: Path) -> None:
    """Limits keyed by provider name alone were never found, so nothing was limited."""
    chosen = ProviderConfig(kind="openai", model="m-override", limits=Limits(requests_per_minute=1))
    paths = compose.Paths.of(Config(), tmp_path / "flightdeck.toml")
    paths.local.mkdir(parents=True, exist_ok=True)
    ledger = compose.quota_ledger(paths, "groq", chosen)
    ledger.reserve("groq", "m-override", 10)
    with pytest.raises(QuotaExhaustedError):
        ledger.reserve("groq", "m-override", 10)


def test_a_hosted_provider_is_built_with_the_real_constructor(tmp_path: Path) -> None:
    chosen = ProviderConfig(kind="openai", model="m", base_url="http://127.0.0.1:9/v1")
    paths = compose.Paths.of(Config(), tmp_path / "flightdeck.toml")
    paths.local.mkdir(parents=True, exist_ok=True)
    source = compose.provider_source(Config(), paths, SUITE, "local", chosen)
    assert isinstance(source, compose.SharedProvider)
    first, second = (
        source.for_trial(
            CassetteRef(corpus="c", subject="s", task="t", fault_plan="clean", seed=1, trial=n), ""
        )
        for n in (0, 1)
    )
    assert isinstance(first, TrialProvider)
    assert first is not second
    assert isinstance(compose.hosted_provider(Config(), paths, "local", chosen), WaitingProvider)


def test_the_judge_keeps_its_own_temperature() -> None:
    body = {"temperature": 0.9, "top_p": 0.5}
    config = Config(providers={"local": ProviderConfig(kind="openai", model="m", extra_body=body)})
    assert compose.judge_config(config, "local", None).extra_body == {"top_p": 0.5}


def test_calibration_files_are_validated(tmp_path: Path) -> None:
    path = tmp_path / "calibration.json"
    assert compose.load_calibration(path) is None
    path.write_text('{"seconds_per_trial": {"local": "slow"}}')
    with pytest.raises(ConfigError):
        compose.load_calibration(path)
    path.write_text("{}")
    assert compose.load_calibration(path) == {}


def test_agent_sources_must_exist() -> None:
    config = Config(project=ProjectConfig(suite="no_pkg_here:S"))
    with pytest.raises(ConfigError, match="cannot find the sources"):
        compose.agent_root(config, "loop")


SUBJECTS_SUITE = Config(project=ProjectConfig(suite="flightdeck_subjects.suite:SUITE"))


def test_each_agent_has_its_own_sources() -> None:
    loop = compose.agent_root(SUBJECTS_SUITE, "loop")
    graph = compose.agent_root(SUBJECTS_SUITE, "graph")
    assert (loop.name, graph.name) == ("loop", "graph")
    assert compose.agent_identity(SUBJECTS_SUITE, "graph").startswith("graph@")
    assert compose.agent_sources(SUBJECTS_SUITE, "graph") == (graph, [loop])
    assert compose.agent_sources(SUBJECTS_SUITE, "loop") == (loop, [])


def fake_suite(root: Path, monkeypatch: pytest.MonkeyPatch, graph_init: str) -> Config:
    """A suite package ``idsuite`` with agents ``loop`` and ``graph`` under ``root``."""
    for name in [n for n in sys.modules if n == "idsuite" or n.startswith("idsuite.")]:
        monkeypatch.delitem(sys.modules, name)
    agents = root / "idsuite" / "agents"
    for agent in ("loop", "graph"):
        (agents / agent).mkdir(parents=True)
    (root / "idsuite" / "__init__.py").write_text("")
    (agents / "__init__.py").write_text("")
    (agents / "loop" / "__init__.py").write_text("")
    (agents / "loop" / "units.py").write_text("LIMIT = 12\n")
    (agents / "graph" / "__init__.py").write_text(graph_init)
    monkeypatch.syspath_prepend(str(root))
    return Config(project=ProjectConfig(suite="idsuite.suite:SUITE"))


def test_an_agent_identity_covers_the_packages_it_declares(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = fake_suite(tmp_path, monkeypatch, 'SOURCE_PACKAGES = ("idsuite.agents.loop",)\n')
    loop, graph = (compose.agent_identity(config, a) for a in ("loop", "graph"))
    units = tmp_path / "idsuite" / "agents" / "loop" / "units.py"
    units.write_text("LIMIT = 13\n")
    assert compose.agent_identity(config, "graph") != graph, "a loop change is a graph change"
    assert compose.agent_identity(config, "loop") != loop
    loop = compose.agent_identity(config, "loop")
    (tmp_path / "idsuite" / "agents" / "graph" / "nodes.py").write_text("STEPS = 2\n")
    assert compose.agent_identity(config, "loop") == loop, "a graph change is not a loop change"
    assert compose.agent_identity(config, "graph") != graph


@pytest.mark.parametrize(
    ("graph_init", "message"),
    [
        ('SOURCE_PACKAGES = "idsuite.agents.loop"\n', "must be a tuple"),
        ('SOURCE_PACKAGES = ("idsuite.agents.nope",)\n', "do not exist: idsuite.agents.nope"),
    ],
)
def test_declared_source_packages_are_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, graph_init: str, message: str
) -> None:
    config = fake_suite(tmp_path, monkeypatch, graph_init)
    with pytest.raises(ConfigError, match=message):
        compose.agent_identity(config, "graph")


def test_a_declared_package_without_sources_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "own").mkdir()
    (tmp_path / "own" / "a.py").write_text("")
    (tmp_path / "empty").mkdir()
    assert code_identity("x", tmp_path / "own") == code_identity("x", tmp_path / "own", ())
    with pytest.raises(ConfigError, match="no Python sources"):
        code_identity("x", tmp_path / "own", [tmp_path / "empty"])


def test_an_agent_whose_extra_is_missing_is_reported_when_looked_up(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [n for n in sys.modules if n.startswith(("langgraph", "flightdeck_subjects.agents.graph"))]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "langgraph", None)
    with pytest.raises(
        ConfigError, match=r"agent 'graph' cannot be loaded: .*flightdeck-subjects\[langgraph\]"
    ):
        compose.agent_root(SUBJECTS_SUITE, "graph")
    assert compose.agent_root(SUBJECTS_SUITE, "loop").name == "loop"


def test_unimportable_components_are_typed_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "flightdeck.stats.agreement", None)
    with pytest.raises(compose.ComponentUnavailableError, match="is not available"):
        compose.component("cohen_kappa")


def test_results_json_is_sorted_and_atomic(tmp_path: Path) -> None:
    out = tmp_path / "results" / "x.json"
    compose.write_json(out, {"b": 1, "a": [1, 2]})
    assert out.read_text() == '{\n  "a": [\n    1,\n    2\n  ],\n  "b": 1\n}\n'
    assert sorted(p.name for p in out.parent.iterdir()) == ["x.json"]


def test_retention_is_undefined_when_clean_success_is_zero() -> None:
    paired = compose.PairedRetention(seed=1)
    assert paired([(1, 4)], [(0, 4)], "tool-timeout") is None
    defined = paired([(2, 4)], [(4, 4)], "tool-timeout")
    assert defined is not None
    assert 0.0 <= defined.lo <= defined.estimate <= defined.hi


def test_each_process_gets_its_own_worker_state_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two processes sharing worker state files corrupted each other's tool servers."""
    paths = compose.Paths.of(Config(), tmp_path / "flightdeck.toml")
    monkeypatch.setattr(compose, "MEMORY", memory := tmp_path / "shm")
    for parent in (paths.workers, memory):
        first, second = compose.worker_root(paths), compose.worker_root(paths)
        assert first != second
        assert first.parent == second.parent == parent, "in memory once the machine has such a folder"
        assert first.is_dir()
        assert second.is_dir()
        memory.mkdir(exist_ok=True)


def test_the_trial_bound_comes_from_the_provider() -> None:
    assert ProviderConfig(kind="simulated", model="m").trial_timeout_s == 600.0
    assert ProviderConfig(kind="openai", model="m", trial_timeout_s=7200).trial_timeout_s == 7200
