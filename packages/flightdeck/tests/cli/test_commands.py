"""Every subcommand through main(), on a throwaway project with fake components."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import types
import unicodedata
from pathlib import Path

import msgspec
import pytest
from cli_project import Project
from fakes import SECRET

from flightdeck.cli import commands, compose
from flightdeck.cli.commands import run_boundary
from flightdeck.cli.doctor import Finding
from flightdeck.cli.main import main
from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.config import ProviderConfig
from flightdeck.contracts.errors import ConfigError
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.contracts.ports import TrialKey
from flightdeck.contracts.results import Decision, ReplayFidelity
from flightdeck.gate.cli_entry import EXIT_FOR, Comparison, run_gate
from flightdeck.gate.cli_entry import GateDeps as GateProtocol
from flightdeck.proxy.http_main import HttpProxyOptions
from flightdeck.proxy.main import ProxyOptions
from flightdeck.report.judge import JudgeEntry, JudgeStatus, judge_file, judge_settings
from flightdeck.runner.store import RunKind, SqliteRunStore

type Capture = pytest.CaptureFixture[str]


def run_json(project: Project, capsys: Capture, *args: str) -> tuple[int, dict[str, object]]:
    code = main(project.argv(*args, "--json"))
    out = capsys.readouterr().out.strip().splitlines()
    return code, json.loads(out[-1])


def runs(project: Project) -> SqliteRunStore:
    return SqliteRunStore(project.root / ".local" / "runs.sqlite")


def test_record_one_cell_then_replay_it(project: Project, capsys: Capture) -> None:
    code, out = run_json(project, capsys, "record", "--corpus", "sim", "--task", "alpha-01", "--trials", "2")
    assert code == ExitCode.OK
    assert out["trials"] == 2
    assert out["verdicts"] == {"pass": 2, "fail": 0, "diverged": 0, "errored": 0}
    assert not out["baseline"]
    assert sorted(project.store().saved) == [
        "sim/alpha/alpha-01/clean/s20261219-t0",
        "sim/alpha/alpha-01/clean/s20261219-t1",
    ]
    manifest = project.store().saved["sim/alpha/alpha-01/clean/s20261219-t0"].manifest
    assert manifest.agent.startswith("loop@")
    assert len(manifest.agent) == len("loop@") + 12
    assert (manifest.normalisation_rules, manifest.redaction_rules) == ("norm-test", "red-test")
    assert manifest.recorder_version.startswith("flightdeck ")

    code, out = run_json(project, capsys, "replay", "--corpus", "sim", "--all")
    assert code == ExitCode.OK
    assert {k: out[k] for k in ("replayed", "matched", "model_tokens", "tool_side_effects")} == {
        "replayed": 2,
        "matched": 2,
        "model_tokens": 0,
        "tool_side_effects": 0,
    }
    written = (project.root / "results" / "replay-fidelity.json").read_bytes()
    report = msgspec.json.decode(written, type=ReplayFidelity)
    assert json.loads(msgspec.json.encode(report)) == out
    assert (report.simulated, report.command) == (True, "flightdeck replay --corpus sim --all")


def test_replay_reports_mismatches_with_exit_four(project: Project, capsys: Capture) -> None:
    main(project.argv("record", "--corpus", "sim", "--task", "alpha-01"))
    for recorded in project.store().saved.values():
        recorded.tampered = True
    capsys.readouterr()
    assert main(project.argv("replay", "--corpus", "sim", "--all")) == ExitCode.FOUND_PROBLEMS
    out = capsys.readouterr().out
    assert "replayed 1, matched 0" in out
    assert "cassettes/sim/alpha/alpha-01/clean/s20261219-t0: chain: the recorded hash chain" in out


def test_replay_of_an_empty_corpus_is_an_error(project: Project, capsys: Capture) -> None:
    code, out = run_json(project, capsys, "replay", "--corpus", "nothing", "--all")
    assert code == ExitCode.ERROR
    assert "no recorded trajectories" in str(out["message"])


@pytest.mark.slow
def test_record_all_records_the_e1_corpus_as_baseline(project: Project, capsys: Capture) -> None:
    code, out = run_json(project, capsys, "record", "--corpus", "sim", "--all", "--workers", "6")
    assert code == ExitCode.OK
    tasks = 4
    assert out["trials"] == tasks * (2 * 8 + 15)
    assert out["baseline"]
    verdicts = out["verdicts"]
    assert isinstance(verdicts, dict)
    assert verdicts["errored"] == 2 * 8 + 15, "the crashing task errors in every cell"
    with runs(project) as store:
        [run] = store.runs()
    assert run.baseline
    assert run.kind is RunKind.RECORD


def test_run_experiment_prints_an_estimate_and_resumes(
    project: Project, capsys: Capture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FLIGHTDECK_TEST_KEY", "k")
    project.calls.hosted_quota_after = 40
    code = main(project.argv("run", "--experiment", "E4b", "--provider", "hosted", "--resume"))
    printed = capsys.readouterr().out
    assert code == ExitCode.RESUMABLE
    assert printed.startswith("estimated duration: ")
    assert "for 64 trials (config defaults)" in printed
    assert "rerun with --resume" in printed
    results = project.root / "results" / "experiments" / "E4b-hosted-model.jsonl"
    partial = len(results.read_text().splitlines())
    assert 0 < partial < 64
    assert project.calls.ledgers[0]["limits"]

    project.calls.hosted_quota_after = None
    (project.root / ".local" / "calibration.json").write_text('{"seconds_per_trial": {"hosted": 2.0}}')
    code, out = run_json(project, capsys, "run", "--experiment", "E4b", "--provider", "hosted", "--resume")
    assert code == ExitCode.OK
    assert out["resumed_from"] == partial
    assert out["trials"] == 64
    # The daily request limit, not the calibrated time per trial, bounds this estimate.
    assert out["estimate"] == {"trials": 64, "seconds": 64 * 5 / 1000 * 86400, "source": "calibration"}
    assert len(results.read_text().splitlines()) == 64
    # Experiment trajectories go to the machine-local cassette root, never cassettes/.
    assert project.stores.get(project.root / ".local" / "cassettes") is not None
    assert project.stores.get(project.root / "cassettes") is None


def test_run_needs_the_provider_key(project: Project, capsys: Capture) -> None:
    code, out = run_json(project, capsys, "run", "--experiment", "E4b", "--provider", "hosted")
    assert code == ExitCode.ERROR
    assert "FLIGHTDECK_TEST_KEY" in str(out["message"])


def test_unknown_provider_is_an_error(project: Project, capsys: Capture) -> None:
    code, out = run_json(
        project, capsys, "record", "--corpus", "s", "--task", "alpha-01", "--provider", "nope"
    )
    assert code == ExitCode.ERROR
    assert "no provider 'nope'" in str(out["message"])


def test_gate_and_report_delegate_with_their_deps(project: Project, capsys: Capture) -> None:
    argv = project.argv(
        "gate", "--baseline", "loop", "--candidate", "chatty", "--strategy", "fixed-n", "--json"
    )
    assert main(argv) == ExitCode.OK
    [(gate_args, deps)] = project.calls.gate
    assert gate_args == [*argv[argv.index("gate") + 1 : -1], "--mode", "replay-then-live", "--json"]
    assert isinstance(deps, compose.GateDeps)
    assert deps.task_ids() == ["alpha-01", "alpha-02", "beta-01", "crash-01"]
    assert (deps.config.seed, deps.simulated) == (20261219, True)
    deps.output("decision line")
    assert capsys.readouterr().out == "decision line\n"
    code, out = run_json(project, capsys, "gate", "--strategy", "fixed-n")
    assert (code, out["error"]) == (ExitCode.ERROR, "ConfigError")
    assert main(project.argv("report", "--readme")) == ExitCode.OK
    [report_deps] = project.calls.report
    assert isinstance(report_deps, compose.ReportDeps)
    assert report_deps.site_data_dir == project.root / "site" / "data"
    assert report_deps.results.label == "results"


def test_gate_mutants_calibrates_then_delegates_and_summarises(
    project: Project, capsys: Capture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The baseline import has its own tests (test_baseline_import.py); this fake
    # project has no recorded corpus to import.
    ensured: list[Path] = []
    monkeypatch.setattr(compose, "ensure_baseline", lambda config, path, provider: ensured.append(path))
    code = main(project.argv("gate", "--mutants", "--tier", "1", "--json"))
    captured = capsys.readouterr()
    assert code == ExitCode.OK
    assert len(ensured) == 1, "the baseline is ensured once, before any worker starts"
    summary = json.loads(captured.out)
    assert (summary["results"], summary["rows"], summary["tier"]) == ("results/mutants.json", 0, 1)
    assert "calibrating" in captured.err
    assert "progress line" in captured.err
    [(argv, deps)] = project.calls.mutants
    assert argv[:6] == ["--mutants", "--tier", "1", "--out", "results/mutants.json", "--seconds-per-trial"]
    assert isinstance(deps, compose.MutantDeps)
    assert deps.worker_factory == compose.MUTANT_WORKER_FACTORY
    assert deps.repo_root == project.root
    assert deps.simulated
    assert deps.scenarios["M05"] == "pagination-stopped-early"
    assert deps.launcher.extra_env[compose.CONFIG_ENV] == str(project.config.resolve())  # type: ignore[attr-defined]
    calibration = json.loads((project.root / ".local" / "calibration.json").read_text())
    assert calibration["seconds_per_trial"]["simulated"] > 0
    # A second run reads the saved calibration instead of measuring again.
    assert main(project.argv("gate", "--mutants", "--json")) == ExitCode.OK
    assert "calibrating" not in capsys.readouterr().err
    assert main(project.argv("gate", "--mutants", "--tier", "2")) == ExitCode.OK
    assert project.calls.mutants[-1][0][4] == "results/mutants-tier2.json"
    project.calls.mutants_code = 3
    code, out = run_json(project, capsys, "gate", "--mutants")
    assert (code, out["error"]) == (ExitCode.ERROR, "mutants_failed")


def test_gate_mutants_passes_on_how_to_run_the_suite(
    project: Project, capsys: Capture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(compose, "ensure_baseline", lambda config, path, provider: None)
    code, out = run_json(project, capsys, "gate", "--mutants", "--fresh", "--jobs", "4")
    [argv, deps] = project.calls.mutants[-1]
    assert (code, out["results"], argv[-3:]) == (
        ExitCode.OK,
        "results/mutants.json",
        ["--jobs", "4", "--fresh"],
    )
    published = project.root / "cassettes" / "mutants"
    assert deps.launcher.extra_env[compose.RECORDINGS_ENV] == str(published)

    assert main(project.argv("gate", "--mutants", "--tier", "2")) == ExitCode.OK
    local = project.root / ".local" / "cassettes" / "mutants-tier2"
    assert project.calls.mutants[-1][1].launcher.extra_env[compose.RECORDINGS_ENV] == str(local)
    capsys.readouterr()

    code, out = run_json(project, capsys, "gate", "--mutants", "--record-scenarios")
    assert (code, out["scenarios"]) == (ExitCode.OK, "recorded")

    project.calls.mutants_code = ExitCode.FOUND_PROBLEMS
    code, out = run_json(project, capsys, "gate", "--mutants", "--sample", "7")
    [argv, deps] = project.calls.mutants[-1]
    assert (code, out["error"]) == (ExitCode.FOUND_PROBLEMS, "sample_differs")
    assert argv[argv.index("--out") + 1] == ".local/mutant-sample/mutants.json"
    assert argv[argv.index("--committed") + 1] == "results/mutants.json"
    assert argv[-2:] == ["--sample", "7"]
    scratch = project.root / ".local" / "mutant-sample" / "cassettes"
    assert deps.launcher.extra_env[compose.RECORDINGS_ENV] == str(scratch)


async def test_gate_deps_bind_agents_by_name_to_their_code(project: Project) -> None:
    assembly = compose.assemble(compose.Request(config_path=project.config, provider="simulated"))
    deps = compose.GateDeps(assembly, output=lambda _text: None)
    base = deps.binding("loop")
    assert deps.binding("loop") is base
    assert base.identity.startswith("loop@")
    executor = deps.executor(Mode.REPLAY_THEN_LIVE)
    key = TrialKey(task="alpha-01", fault_plan="clean", seed=1, trial=0)
    first = await executor.run("loop", key)
    assert first.outcome.verdict.value == "pass"
    assert first.agent == base.identity
    assert await executor.replay_clean("loop", key) is False, "the baseline corpus is never written"
    assert executor.recorded("chatty", key) is None
    assert [r.kind for r in deps.store.runs()] == [RunKind.GATE]
    deps.store.close()


def test_the_real_gate_runs_on_these_deps(project: Project, capsys: Capture) -> None:
    assembly = compose.assemble(compose.Request(config_path=project.config, provider="simulated"))
    lines: list[str] = []
    deps: GateProtocol = compose.GateDeps(assembly, output=lines.append)
    with assembly.store:
        code = run_gate(
            ["--baseline", "loop", "--candidate", "chatty", "--strategy", "fixed-n", "--json"], deps
        )
    result = json.loads(lines[-1])
    # No corpus is recorded, so both agents run live; they differ in wording only and
    # have no discordant pairs. The fake suite's crash-01
    # task crashes its tool server (an infrastructure failure), so a quarter of the
    # trials are errored, above the 10% exclusion bound: inconclusive, not pass.
    assert result["decision"] == "inconclusive"
    assert result["errored_trials"] == 16
    assert "16 of 64 candidate trials were excluded" in result["reason"]
    assert code == EXIT_FOR[Decision.INCONCLUSIVE]
    assert (result["tasks_total"], result["simulated"]) == (4, True)
    assert result["tokens"] > 0
    assert result["baseline_tokens"] > 0
    assert result["reason"].endswith("baseline: live trials of loop, which has no recording in corpus sim")


def _comparison(project: Project, baseline: str, candidate: str, **request: str) -> Comparison:
    fields = {"provider": "simulated", **request}
    assembly = compose.assemble(compose.Request(config_path=project.config, **fields))  # type: ignore[arg-type]
    with assembly.store:
        deps = compose.GateDeps(assembly, output=lambda _text: None)
        return deps.comparison(Mode.REPLAY_THEN_LIVE, baseline, candidate)


GATE_KEY = TrialKey(task="alpha-01", fault_plan="clean", seed=20261219, trial=0)


def _record_gate_key(project: Project, capsys: Capture) -> None:
    assert main(project.argv("record", "--corpus", "sim", "--task", "alpha-01")) == ExitCode.OK
    capsys.readouterr()


def test_the_baseline_is_the_recording_whatever_the_working_tree_holds(
    project: Project, capsys: Capture
) -> None:
    _record_gate_key(project, capsys)
    [recorded] = [cassette.manifest for cassette in project.store().saved.values()]
    # The working tree moves on; the recorded baseline does not.
    agent = project.root / "src" / "fake_suite" / "agents" / "loop.py"
    agent.write_text("def run() -> str:\n    return 'changed'\n")
    sides = _comparison(project, "loop", "loop")
    assert sides.baseline != sides.candidate
    base = sides.executor.recorded(sides.baseline, GATE_KEY)
    assert base is not None
    assert (base.agent, base.tokens) == (recorded.agent, 0)
    assert base.trajectory_hash == recorded.trajectory_hash
    assert sides.source == f"baseline: recorded corpus sim, {recorded.agent}"


def test_an_agent_without_a_recording_is_not_compared_with_itself(project: Project, capsys: Capture) -> None:
    with pytest.raises(ConfigError, match="flightdeck record --corpus sim --all --provider simulated"):
        _comparison(project, "loop", "loop")
    _record_gate_key(project, capsys)
    with pytest.raises(ConfigError, match="no recording of 'chatty'"):
        _comparison(project, "chatty", "chatty")


def test_a_live_baseline_gets_no_credit_from_another_agents_recording(
    project: Project, capsys: Capture
) -> None:
    _record_gate_key(project, capsys)
    sides = _comparison(project, "chatty", "loop")
    assert sides.source.startswith("baseline: live trials of chatty")
    # loop replays its own recording cleanly, which says nothing about chatty.
    assert not asyncio.run(sides.executor.replay_clean(sides.candidate, GATE_KEY))


def test_a_recording_made_with_another_model_is_refused(project: Project, capsys: Capture) -> None:
    _record_gate_key(project, capsys)
    with pytest.raises(ConfigError, match=r"was recorded with provider simulated@.* and model simulated-v1"):
        _comparison(project, "loop", "loop", model="simulated-v2")


def test_a_corpus_of_two_agent_versions_is_not_one_baseline(project: Project, capsys: Capture) -> None:
    _record_gate_key(project, capsys)
    agent = project.root / "src" / "fake_suite" / "agents" / "loop.py"
    agent.write_text("def run() -> str:\n    return 'changed'\n")
    assert main(project.argv("record", "--corpus", "sim", "--task", "alpha-02")) == ExitCode.OK
    with pytest.raises(ConfigError, match="2 versions"):
        _comparison(project, "loop", "chatty")


def test_gate_reads_the_corpus_of_the_provider_it_is_given(
    project: Project, capsys: Capture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FLIGHTDECK_TEST_KEY", "k")
    sides = ("--baseline", "loop", "--candidate", "loop")
    for extra in ((), ("--provider", "hosted"), ("--provider", "hosted", "--model", "org/m:1")):
        assert main(project.argv("gate", *sides, *extra)) == ExitCode.OK
    corpora = [deps.assembly.factory.corpus for _, deps in project.calls.gate]  # type: ignore[misc]
    assert corpora == ["sim", "hosted-hosted-model", "hosted-org_m_1"]


HOSTILE = "\x1b]0;owned\x07\u202etxt"


@pytest.mark.parametrize(
    "command", [("record", "--corpus", "s", "--task", "t"), ("replay", "--corpus", "s", "--all")]
)
def test_a_hostile_configuration_value_is_printed_escaped(
    project: Project, capsys: Capture, command: tuple[str, ...]
) -> None:
    text = project.config.read_text()
    project.config.write_text(text.replace('kind = "simulated"', f"kind = {json.dumps(HOSTILE)}", 1))
    assert main(project.argv(*command, "--provider", HOSTILE)) == ExitCode.ERROR
    out = capsys.readouterr().out
    assert out.startswith("error: ")
    assert out.endswith("\n")
    assert not any(unicodedata.category(char) in {"Cc", "Cf"} for char in out[:-1]), repr(out)


def test_an_error_quoting_a_recorded_value_is_printed_escaped(project: Project, capsys: Capture) -> None:
    def broken(_args: argparse.Namespace) -> ExitCode:
        raise ConfigError(f"cannot read {HOSTILE}")

    assert run_boundary(broken, argparse.Namespace(json=False)) == ExitCode.ERROR
    assert capsys.readouterr().out == "error: cannot read \\x1b]0;owned\\x07\\u202etxt\n"
    assert run_boundary(broken, argparse.Namespace(json=True)) == ExitCode.ERROR
    line = capsys.readouterr().out
    assert json.loads(line)["message"] == f"cannot read {HOSTILE}"
    assert "\x1b" not in line


def test_gate_errors_are_one_json_document(project: Project, capsys: Capture) -> None:
    code, out = run_json(
        project, capsys, "gate", "--baseline", "loop", "--candidate", "loop", "--provider", "nope"
    )
    assert (code, out["error"]) == (ExitCode.ERROR, "ConfigError")


def test_gc_prunes_runs_and_cassette_blobs(project: Project, capsys: Capture) -> None:
    for _ in range(4):
        main(project.argv("record", "--corpus", "sim", "--task", "alpha-01"))
    (project.root / "cassettes" / "sim").mkdir(parents=True)
    (project.root / "cassettes" / "sim.branches" / "loop-1").mkdir(parents=True)
    capsys.readouterr()
    code, out = run_json(project, capsys, "gc")
    assert code == ExitCode.OK
    assert out == {"runs_deleted": 2, "trials_deleted": 2, "blobs_deleted": 0}
    code, out = run_json(project, capsys, "gc", "--keep", "1")
    assert out["runs_deleted"] == 1


def test_scan_reports_file_and_rule_never_the_secret(project: Project, capsys: Capture) -> None:
    leaky = project.root / "leaky.txt"
    leaky.write_text(f"token {SECRET}\n")
    clean = project.root / "clean.txt"
    clean.write_text("nothing here\n")
    assert main(project.argv("scan", "--paths", str(clean))) == ExitCode.OK
    assert "no findings" in capsys.readouterr().out
    assert main(project.argv("scan", "--paths", str(leaky), str(clean))) == ExitCode.FOUND_PROBLEMS
    out = capsys.readouterr().out
    assert f"{leaky}: test-key-format" in out
    assert SECRET not in out


def _labels(n: int, label: str = "pass") -> list[dict[str, str]]:
    return [{"trajectory_id": f"{i:064x}", "label": label, "note": ""} for i in range(n)]


def test_label_export_writes_normalised_labels(project: Project, capsys: Capture) -> None:
    source = project.root / "export.json"
    rows = _labels(3)
    rows[0]["label"] = "  PASS "
    source.write_text(json.dumps(list(reversed(rows))))
    code, out = run_json(project, capsys, "label-export", str(source))
    assert code == ExitCode.OK
    written = json.loads((project.root / ".local" / "labels.json").read_text())
    assert [row["trajectory_id"] for row in written] == [r["trajectory_id"] for r in _labels(3)]
    assert {row["label"] for row in written} == {"pass"}
    code, out = run_json(project, capsys, "label-export", str(source), "--out", str(project.root / "x.json"))
    assert out["out"] == str(project.root / "x.json")


def _judge_file(path: Path, labels: list[dict[str, str]]) -> None:
    settings = judge_settings("hosted", ProviderConfig(kind="openai", model="m"), "sim")
    entries = {
        row["trajectory_id"]: JudgeEntry(
            trajectory_id=row["trajectory_id"], status=JudgeStatus.LABELLED, label=row["label"]
        )
        for row in labels
    }
    path.write_bytes(msgspec.json.encode(judge_file(settings, entries)))


def test_judge_agreement_refuses_under_thirty_labels(project: Project, capsys: Capture) -> None:
    owner, judge = project.root / "owner.json", project.root / "judge.json"
    owner.write_text(json.dumps(_labels(29)))
    _judge_file(judge, _labels(40))
    code, out = run_json(project, capsys, "judge-agreement", str(owner), "--judge", str(judge))
    assert code == ExitCode.ERROR
    assert "at least 30" in str(out["message"])

    owner.write_text(json.dumps(_labels(40)))
    _judge_file(judge, _labels(20))
    code, out = run_json(project, capsys, "judge-agreement", str(owner), "--judge", str(judge))
    assert code == ExitCode.ERROR

    _judge_file(judge, _labels(30) + _labels(40, "fail")[30:])
    code, out = run_json(project, capsys, "judge-agreement", str(owner), "--judge", str(judge))
    assert code == ExitCode.OK
    assert out == {"kappa": 0.75, "n": 40, "judge_unparseable": 0, "prompt_id": "judge-v1"}


def test_fork_is_documented_as_not_implemented(project: Project, capsys: Capture) -> None:
    code, out = run_json(project, capsys, "fork", "some/cassette", "--step", "3", "--fault", "timeout")
    assert code == ExitCode.ERROR
    assert out["error"] == "not_implemented"
    assert "P2" in str(out["message"])


def test_diff_prints_aligned_steps_and_the_first_divergence(project: Project, capsys: Capture) -> None:
    main(project.argv("record", "--corpus", "sim", "--task", "alpha-01"))
    main(project.argv("record", "--corpus", "sim", "--task", "beta-01"))
    capsys.readouterr()
    a = project.root / "cassettes" / "sim" / "alpha" / "alpha-01" / "clean" / "s20261219-t0"
    b = project.root / "cassettes" / "sim" / "beta" / "beta-01" / "clean" / "s20261219-t0"
    assert main(project.argv("diff", str(a), str(a))) == ExitCode.OK
    assert "no divergence" in capsys.readouterr().out
    code, out = run_json(project, capsys, "diff", str(a), str(b))
    assert code == ExitCode.OK
    assert out["first_divergence"] == 0
    assert main(project.argv("diff", str(a), str(b))) == ExitCode.OK
    text = capsys.readouterr().out
    assert "first divergence at row 0" in text
    assert "a request: " in text
    assert main(project.argv("diff", str(project.root), str(b))) == ExitCode.ERROR


def test_doctor_lists_problems_with_fixes(
    project: Project, capsys: Capture, monkeypatch: pytest.MonkeyPatch
) -> None:
    findings = [
        Finding(name="uv", ok=True, detail="/bin/uv"),
        Finding(name="node", ok=False, detail="not found", fix="nvm install 20"),
    ]
    monkeypatch.setattr(compose, "doctor_probe", object)
    monkeypatch.setattr("flightdeck.cli.commands.run_checks", lambda probe, salt: findings)
    assert main(project.argv("doctor")) == ExitCode.FOUND_PROBLEMS
    out = capsys.readouterr().out
    assert "MISSING node: not found" in out
    assert "to fix node: nvm install 20" in out
    monkeypatch.setattr("flightdeck.cli.commands.run_checks", lambda probe, salt: findings[:1])
    assert main(["--config", str(project.root / "absent.toml"), "doctor"]) == ExitCode.OK


def test_servers_bind_loopback_through_compose(
    project: Project, capsys: Capture, monkeypatch: pytest.MonkeyPatch
) -> None:
    served: list[tuple[object, int]] = []
    monkeypatch.setattr(compose, "serve_asgi", lambda app, port: served.append((app, port)))
    dist = project.root / "ui" / "dist"
    dist.mkdir(parents=True)
    (dist / "index.html").write_text(
        '<meta http-equiv="Content-Security-Policy" content="default-src \'self\'">'
    )
    assert main(project.argv("ui", "--port", "8123")) == ExitCode.OK
    assert main(project.argv("gateway")) == ExitCode.OK
    assert main(project.argv("gateway", "--port", "9001")) == ExitCode.OK
    assert [port for _, port in served] == [8123, 0, 9001]


def test_proxy_passes_the_server_command(project: Project, capsys: Capture) -> None:
    hub = ("--hub", "http://127.0.0.1:1", "--token", "tok")
    assert main(project.argv("proxy", *hub, "--", "python", "-m", "server")) == ExitCode.OK
    [options] = project.calls.proxy
    assert isinstance(options, ProxyOptions)
    assert (options.command, options.hub_url, options.token) == (("python", "-m", "server"), hub[1], "tok")
    assert main(project.argv("proxy", *hub)) == ExitCode.ERROR
    assert main(project.argv("proxy", "--", "python")) == ExitCode.USAGE


def test_proxy_with_an_upstream_fronts_a_streamable_http_server(project: Project, capsys: Capture) -> None:
    hub = ("--hub", "http://127.0.0.1:1", "--token", "tok")
    upstream = "http://127.0.0.1:9000/mcp"
    code, payload = run_json(project, capsys, "proxy", *hub, "--upstream", upstream, "--port", "8123")
    assert code == ExitCode.OK
    assert payload == {"url": "http://127.0.0.1:4321", "upstream": upstream}
    [options] = project.calls.http_proxy
    assert isinstance(options, HttpProxyOptions)
    assert (options.upstream_url, options.hub_url, options.token, options.port) == (
        upstream,
        hub[1],
        "tok",
        8123,
    )
    assert main(project.argv("proxy", *hub, "--upstream", upstream)) == ExitCode.OK
    assert capsys.readouterr().out.strip() == "url: http://127.0.0.1:4321"
    assert project.calls.http_proxy[-1].port == 0
    assert main(project.argv("proxy", *hub, "--upstream", upstream, "--", "python")) == ExitCode.ERROR
    assert main(project.argv("proxy", *hub, "--port", "1", "--", "python")) == ExitCode.ERROR
    assert project.calls.proxy == []


async def test_the_proxy_serves_on_loopback() -> None:
    async def app(scope: object, receive: object, send: object) -> None:
        raise AssertionError("no request is sent")

    listening = await commands._serve_loopback(app, 0)
    assert listening.url.startswith("http://127.0.0.1:")
    await listening.aclose()


def test_missing_components_are_reported_not_crashed(
    project: Project, capsys: Capture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(
        sys.modules, "flightdeck.stats.agreement", types.ModuleType("flightdeck.stats.agreement")
    )
    owner, judge = project.root / "owner.json", project.root / "judge.json"
    owner.write_text(json.dumps(_labels(30)))
    _judge_file(judge, _labels(30))
    code, out = run_json(project, capsys, "judge-agreement", str(owner), "--judge", str(judge))
    assert code == ExitCode.ERROR
    assert out["error"] == "ComponentUnavailableError"
    assert "flightdeck.stats.agreement:cohen_kappa is not available" in str(out["message"])


def test_boundary_turns_surprises_into_exit_codes(capsys: Capture) -> None:
    def boom(_args: argparse.Namespace) -> ExitCode:
        raise RuntimeError(f"leaks {SECRET}")

    def interrupted(_args: argparse.Namespace) -> ExitCode:
        raise KeyboardInterrupt

    assert run_boundary(boom, argparse.Namespace(json=True, command="x")) == ExitCode.ERROR
    out = json.loads(capsys.readouterr().out)
    assert out == {"error": "internal", "message": "RuntimeError"}
    assert run_boundary(interrupted, argparse.Namespace(json=False)) == ExitCode.RESUMABLE


def test_logs_are_written_redacted(project: Project, capsys: Capture) -> None:
    main(project.argv("record", "--corpus", "sim", "--task", "crash-01"))
    import logging

    logging.getLogger("flightdeck.test").warning("key %s", SECRET)
    log = (project.root / ".local" / "logs" / "flightdeck.log").read_text()
    assert "ToolServerError" in log
    assert "key <redacted>" in log
    assert SECRET not in log
    assert project.calls.redactor[0]["salt"] == b"salt"
