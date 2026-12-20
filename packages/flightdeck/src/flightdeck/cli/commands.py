"""Subcommand handlers. Each takes the parsed namespace and returns an ExitCode.

Arguments live in cli/args.py, adapters are built in cli/compose.py, and exit codes
are documented in docs/CLI.md. ``run_boundary`` is the process boundary.
"""

from __future__ import annotations

import argparse
import asyncio
import inspect
import json
import logging
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Protocol, cast

import msgspec

from flightdeck.cli import compose
from flightdeck.cli.args import ADDERS
from flightdeck.cli.diffview import TrajectoryDiff, locate
from flightdeck.cli.doctor import run_checks
from flightdeck.cli.escape import escape_control
from flightdeck.cli.labels import MIN_OWNER_LABELS, normalise, paired, read_labels
from flightdeck.cli.uiserve import StaticSite
from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.config import RedactionConfig
from flightdeck.contracts.errors import ConfigError, FlightdeckError, QuotaExhaustedError
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.contracts.ports import (
    CassetteStageFactory,
    CassetteStore,
    FaultScheduleFactory,
    TaskLike,
    TrajectoryReader,
    TrialKey,
)
from flightdeck.gateway.server import serve_gateway
from flightdeck.proxy.main import ProxyOptions
from flightdeck.runner.batch import Batch, stored_trial
from flightdeck.runner.experiment import (
    ResultsFile,
    estimate_duration,
    format_duration,
    open_run,
    results_path,
    run_experiment,
)
from flightdeck.runner.fidelity import FidelityContext, is_clean, replay_corpus
from flightdeck.runner.hosted import HostedTrial, HostSettings, ProcessHost
from flightdeck.runner.plan import e1_corpus, experiment, grid
from flightdeck.runner.ports import (
    FaultStageFactory,
    GatewayRegistry,
    PipelineFactory,
    ProxySessionFactory,
    RendererFactory,
    TrajectorySessionFactory,
    TransportUpstreamFactory,
)
from flightdeck.runner.store import NewRun, RunKind, RunRow
from flightdeck.runner.toolside import ToolSideParts, tool_sessions
from flightdeck.runner.trial import era_of
from flightdeck.session import FileDraftSpool
from flightdeck_core.types import Interceptor, Upstream

logger = logging.getLogger(__name__)


class NotImplementedYetError(FlightdeckError):
    """A subcommand that exists in the interface but has no implementation yet."""


def add_arguments(name: str, parser: argparse.ArgumentParser) -> None:
    """Per-subcommand arguments. Kept out of main.py so it stays a table."""
    adder = ADDERS.get(name)
    if adder is not None:
        adder(parser)


def emit(args: argparse.Namespace, payload: dict[str, object], text: str) -> None:
    """Print ``payload`` as JSON with --json, otherwise ``text``."""
    if getattr(args, "json", False):
        sys.stdout.write(json.dumps(payload, sort_keys=True) + "\n")
    else:
        sys.stdout.write(text + "\n")


def _line(text: str) -> None:
    sys.stdout.write(text + "\n")


def note(args: argparse.Namespace, text: str) -> None:
    """Progress for people: stderr with --json so stdout stays one JSON document."""
    stream = sys.stderr if getattr(args, "json", False) else sys.stdout
    stream.write(text + "\n")


def run_boundary(handler: Callable[[argparse.Namespace], ExitCode], args: argparse.Namespace) -> ExitCode:
    """The process boundary: typed errors become exit codes with a message."""
    try:
        return handler(args)
    except NotImplementedYetError as exc:
        emit(args, {"error": "not_implemented", "message": str(exc)}, f"error: {exc}")
        return ExitCode.ERROR
    except QuotaExhaustedError as exc:
        emit(args, {"error": "quota_exhausted", "message": str(exc)}, f"stopped: {exc}; rerun with --resume")
        return ExitCode.RESUMABLE
    except FlightdeckError as exc:
        emit(args, {"error": type(exc).__name__, "message": str(exc)}, f"error: {exc}")
        return ExitCode.ERROR
    except KeyboardInterrupt:
        emit(args, {"error": "interrupted"}, "interrupted; rerun with --resume where supported")
        return ExitCode.RESUMABLE
    except Exception as exc:  # the CLI process boundary
        logger.exception("unexpected failure in %s", getattr(args, "command", "?"))
        emit(
            args,
            {"error": "internal", "message": type(exc).__name__},
            f"internal error: {type(exc).__name__}",
        )
        return ExitCode.ERROR


def _config_path(args: argparse.Namespace) -> Path:
    return Path(str(args.config))


def _request(args: argparse.Namespace, **overrides: object) -> compose.Request:
    fields: dict[str, object] = {
        "config_path": _config_path(args),
        "provider": str(args.provider),
        "model": args.model,
        "workers": int(args.workers),
        "corpus": getattr(args, "corpus", "sim"),
    }
    fields.update(overrides)
    return msgspec.convert(fields, compose.Request, from_attributes=True)


def _new_run(asm: compose.Assembly, kind: RunKind, config: dict[str, object]) -> RunRow:
    factory = asm.factory
    return asm.store.create_run(
        NewRun(
            suite=asm.config.project.suite,
            kind=kind,
            agent=factory.agent_id,
            model=factory.model,
            provider=factory.provider,
            simulated=factory.simulated,
            config=config,
        )
    )


def _verdict_counts(asm: compose.Assembly, run_id: str) -> dict[str, int]:
    counts = Counter(t.outcome.verdict.value for t in asm.store.trials(run_id))
    return {verdict: counts.get(verdict, 0) for verdict in ("pass", "fail", "diverged", "errored")}


# ---------------------------------------------------------------- record, replay, run


def record(args: argparse.Namespace) -> ExitCode:
    asm = compose.assemble(_request(args))
    with asm.store:
        return _record(args, asm)


def _record(args: argparse.Namespace, asm: compose.Assembly) -> ExitCode:
    keys: list[TrialKey] = (
        e1_corpus(sorted(asm.factory.tasks))
        if args.all
        else grid([str(args.task)], [str(args.plan)], int(args.trials), int(args.seed))
    )
    scope = "all" if args.all else f"{args.task}/{args.plan}/{args.trials}"
    run = _new_run(asm, RunKind.RECORD, {"command": "record", "corpus": asm.factory.corpus, "scope": scope})
    specs = [asm.factory.spec(run.run_id, key, Mode.RECORD) for key in keys]
    note(args, f"recording {len(specs)} trajectories into {asm.factory.corpus} ({run.run_id})")
    asyncio.run(Batch(asm.store, asm.harness, run.run_id).execute(specs))
    if args.all:
        asm.store.mark_baseline(run.run_id)
    counts = _verdict_counts(asm, run.run_id)
    payload: dict[str, object] = {"run_id": run.run_id, "corpus": asm.factory.corpus, "trials": len(specs)}
    payload |= {"baseline": bool(args.all), "verdicts": counts}
    summary = ", ".join(f"{n} {v}" for v, n in counts.items())
    emit(args, payload, f"recorded {len(specs)} trajectories in {run.run_id}: {summary}")
    return ExitCode.OK


def replay(args: argparse.Namespace) -> ExitCode:
    asm = compose.assemble(_request(args))
    with asm.store:
        return _replay(args, asm)


def _replay(args: argparse.Namespace, asm: compose.Assembly) -> ExitCode:
    corpus = asm.factory.corpus
    if next(iter(asm.cassettes.refs(corpus)), None) is None:
        raise ConfigError(f"corpus {corpus!r} has no recorded trajectories")
    run = _new_run(asm, RunKind.RUN, {"command": "replay", "corpus": corpus})
    context = FidelityContext(
        cassette_dir=_relative_to(asm.paths.cassettes, asm.paths.base),
        simulated=asm.factory.simulated,
        command=f"flightdeck replay --corpus {corpus} --all",
    )
    report = asyncio.run(
        replay_corpus(asm.store, asm.harness, asm.cassettes, asm.factory, run.run_id, context)
    )
    payload = cast(dict[str, object], msgspec.to_builtins(report))
    compose.write_json(asm.paths.results / "replay-fidelity.json", payload)
    lines = [
        f"replayed {report.replayed}, matched {report.matched}, "
        f"model tokens {report.model_tokens}, tool side effects {report.tool_side_effects}"
    ]
    lines += [f"  {escape_control(m.trajectory)}: {escape_control(m.reason)}" for m in report.mismatches]
    emit(args, payload, "\n".join(lines))
    return ExitCode.OK if is_clean(report) else ExitCode.FOUND_PROBLEMS


def _relative_to(path: Path, base: Path) -> str:
    """``path`` as written in public results: relative to the repository root when inside it."""
    return path.relative_to(base).as_posix() if path.is_relative_to(base) else path.as_posix()


def _experiment_corpus(args: argparse.Namespace) -> str:
    suffix = f"-{args.model}" if args.model else ""
    return f"{args.experiment}-{args.provider}{suffix}".replace("/", "_").replace(":", "_")


def run(args: argparse.Namespace) -> ExitCode:
    experiment(str(args.experiment))
    asm = compose.assemble(_request(args, corpus=_experiment_corpus(args), local_cassettes=True))
    with asm.store:
        return _run(args, asm)


def _run(args: argparse.Namespace, asm: compose.Assembly) -> ExitCode:
    defn = experiment(str(args.experiment))
    keys = defn.keys([asm.factory.task(t) for t in sorted(asm.factory.tasks)])
    calibration = compose.load_calibration(asm.paths.calibration)
    estimate = estimate_duration(len(keys), str(args.provider), asm.provider, calibration)
    note(
        args,
        f"estimated duration: {format_duration(estimate.seconds)} for {len(keys)} trials ({estimate.source})",
    )
    run_row = open_run(asm.store, asm.factory, asm.config.project.suite, defn, resume=bool(args.resume))
    out = ResultsFile(
        path=results_path(asm.paths.results, defn.id, asm.factory.model), run=run_row, experiment=defn.id
    )
    summary = asyncio.run(run_experiment(asm.store, asm.harness, asm.factory, defn, run_row, out))
    payload: dict[str, object] = {
        "run_id": run_row.run_id,
        "experiment": defn.id,
        "trials": summary.total,
        "resumed_from": summary.skipped,
        "errored": asm.store.errored_count(run_row.run_id),
        "results": str(out.path),
        "estimate": msgspec.to_builtins(estimate),
    }
    emit(args, payload, f"{defn.id}: {summary.total} trials in {run_row.run_id}, results in {out.path}")
    return ExitCode.OK


# ---------------------------------------------------------------- gate and report


class EntryPoint(Protocol):
    def __call__(self, args: argparse.Namespace, deps: object) -> int: ...


class GateEntryPoint(Protocol):
    def __call__(self, args: Sequence[str], deps: object) -> int: ...


def gate_argv(args: argparse.Namespace) -> list[str]:
    """The gate's own arguments, for flightdeck.gate.cli_entry, which parses them itself."""
    argv = ["--baseline", str(args.baseline), "--candidate", str(args.candidate)]
    argv += ["--strategy", str(args.strategy), "--mode", str(args.mode)]
    return [*argv, "--json"] if args.json else argv


def gate(args: argparse.Namespace) -> ExitCode:
    if args.mutants:
        raise NotImplementedYetError(
            "gate --mutants needs the mutant worker factory, which is wired at integration"
        )
    entry = cast(GateEntryPoint, compose.component("run_gate"))
    deps = compose.GateDeps(compose.assemble(_request(args)), output=_line)
    with deps.store:
        return ExitCode(entry(gate_argv(args), deps))


def report(args: argparse.Namespace) -> ExitCode:
    entry = cast(EntryPoint, compose.component("run_report"))
    deps = compose.report_deps(_config_path(args))
    with deps.store:
        return ExitCode(entry(args, deps))


# ---------------------------------------------------------------- maintenance


def _corpora(root: Path) -> list[str]:
    """Corpus names under a cassette root, replay-then-live branch corpora included."""
    if not root.is_dir():
        return []
    names = []
    for entry in sorted(p for p in root.iterdir() if p.is_dir() and p.name != "blobs"):
        if entry.name.endswith(".branches"):
            names += [f"{entry.name}/{sub.name}" for sub in sorted(entry.iterdir()) if sub.is_dir()]
        else:
            names.append(entry.name)
    return names


def _gc_cassettes(root: Path) -> int:
    corpora = _corpora(root)
    if not corpora:
        return 0
    store: CassetteStore = compose.cassette_store(root)
    return sum(store.gc(corpus) for corpus in corpora)


def gc(args: argparse.Namespace) -> ExitCode:
    config = compose.load_config(_config_path(args))
    paths = compose.Paths.of(config, _config_path(args))
    keep = int(args.keep) if args.keep is not None else config.retention.keep_runs_per_suite
    with compose.run_store(paths) as store:
        pruned = store.gc(keep)
    blobs = _gc_cassettes(paths.cassettes) + _gc_cassettes(paths.experiment_cassettes)
    payload: dict[str, object] = {
        "runs_deleted": pruned.runs_deleted,
        "trials_deleted": pruned.trials_deleted,
    }
    payload["blobs_deleted"] = blobs
    emit(args, payload, f"deleted {pruned.runs_deleted} runs, {pruned.trials_deleted} trials, {blobs} blobs")
    return ExitCode.OK


class FindingLike(Protocol):
    """A scanner finding. It names the file and the rule, never the matched value."""

    @property
    def path(self) -> str: ...

    @property
    def rule(self) -> str: ...


def scan(args: argparse.Namespace) -> ExitCode:
    scan_paths = cast(Callable[[Sequence[Path]], Sequence[FindingLike]], compose.component("scan_paths"))
    findings = scan_paths([Path(p) for p in args.paths])
    rows = [{"path": escape_control(str(f.path)), "rule": escape_control(str(f.rule))} for f in findings]
    text = "\n".join(f"{r['path']}: {r['rule']}" for r in rows) or "no findings"
    emit(args, {"findings": rows}, text)
    return ExitCode.FOUND_PROBLEMS if rows else ExitCode.OK


def doctor(args: argparse.Namespace) -> ExitCode:
    try:
        salt = compose.load_config(_config_path(args)).redaction.salt_file
    except ConfigError:
        salt = RedactionConfig().salt_file
    findings = run_checks(compose.doctor_probe(), Path(salt).expanduser())
    problems = [f for f in findings if not f.ok]
    lines = [f"{'ok ' if f.ok else 'MISSING'} {f.name}: {f.detail}" for f in findings]
    lines += [f"to fix {f.name}: {f.fix}" for f in problems]
    emit(
        args,
        {"checks": [msgspec.to_builtins(f) for f in findings], "problems": len(problems)},
        "\n".join(lines),
    )
    return ExitCode.FOUND_PROBLEMS if problems else ExitCode.OK


# ---------------------------------------------------------------- labels


def label_export(args: argparse.Namespace) -> ExitCode:
    labels = normalise(read_labels(Path(str(args.labels))))
    if args.out is not None:
        out = Path(str(args.out))
    else:
        config = compose.load_config(_config_path(args))
        out = compose.Paths.of(config, _config_path(args)).local / "labels.json"
    compose.write_json(out, [msgspec.to_builtins(label) for label in labels])
    emit(args, {"labels": len(labels), "out": str(out)}, f"wrote {len(labels)} labels to {out}")
    return ExitCode.OK


def judge_agreement(args: argparse.Namespace) -> ExitCode:
    owner = normalise(read_labels(Path(str(args.labels))))
    if len(owner) < MIN_OWNER_LABELS:
        raise ConfigError(f"{len(owner)} owner labels; judge agreement needs at least {MIN_OWNER_LABELS}")
    owner_side, judge_side = paired(owner, normalise(read_labels(Path(str(args.judge)))))
    if len(owner_side) < MIN_OWNER_LABELS:
        raise ConfigError(
            f"the judge labelled {len(owner_side)} of the owner's trajectories; need {MIN_OWNER_LABELS}"
        )
    kappa = cast(Callable[[Sequence[str], Sequence[str]], float], compose.component("cohen_kappa"))
    value = float(kappa(owner_side, judge_side))
    emit(
        args,
        {"kappa": value, "n": len(owner_side)},
        f"Cohen's kappa {value:.3f} over {len(owner_side)} trajectories",
    )
    return ExitCode.OK


# ---------------------------------------------------------------- trajectories


def diff(args: argparse.Namespace) -> ExitCode:
    readers = []
    for path in (Path(str(args.base)), Path(str(args.cand))):
        root, ref = locate(path)
        readers.append(compose.cassette_store(root).reader(ref))
    view = TrajectoryDiff(readers[0], readers[1])
    emit(args, view.payload(), "\n".join(view.lines()))
    return ExitCode.OK


def fork(args: argparse.Namespace) -> ExitCode:
    raise NotImplementedYetError(
        f"fork is planned (P2) and not implemented; {escape_control(str(args.trajectory))} was not changed"
    )


# ---------------------------------------------------------------- servers


def ui(args: argparse.Namespace) -> ExitCode:
    config = compose.load_config(_config_path(args))
    paths = compose.Paths.of(config, _config_path(args))
    site = StaticSite(paths.base / str(args.dist), paths.site_data)
    note(args, f"serving the UI on http://127.0.0.1:{args.port}/")
    compose.serve_asgi(site.app(), int(args.port))
    return ExitCode.OK


def gateway(args: argparse.Namespace) -> ExitCode:
    if args.task is not None:
        return _hosted_gateway(args)
    config = compose.load_config(_config_path(args))
    port = int(args.port) if args.port is not None else config.gateway.port
    app = compose.gateway(compose.gateway_registry())
    note(args, f"gateway on 127.0.0.1:{port}")
    compose.serve_asgi(app, port)
    return ExitCode.OK


def _hosted_gateway(args: argparse.Namespace) -> ExitCode:
    """Process mode: host one trajectory until interrupted (runner/hosted.py)."""
    asm = compose.assemble(_request(args))
    with asm.store:
        mode = Mode(str(args.mode))
        scope: dict[str, object] = {
            "command": "gateway",
            "corpus": asm.factory.corpus,
            "task": str(args.task),
        }
        run_row = _new_run(asm, RunKind.RECORD if mode is Mode.RECORD else RunKind.RUN, scope)
        key = TrialKey(
            task=str(args.task), fault_plan=str(args.plan), seed=int(args.seed), trial=int(args.trial)
        )
        settings = HostSettings(
            cassette_root=asm.paths.cassettes,
            work_root=asm.paths.local / "process",
            fault_plans=asm.paths.fault_plans,
            manifest_info=asm.harness.runner.manifest_info,
        )
        host = ProcessHost(
            asm.harness.runner.parts,
            asm.suite,
            asm.cassettes,
            settings,
            on_result=lambda result: asm.store.record_trial(stored_trial(run_row.run_id, result)),
        )
        trial = host.open(asm.factory.spec(run_row.run_id, key, mode))
        port = int(args.port) if args.port is not None else asm.config.gateway.port
        asyncio.run(_serve_hosted(args, host, trial, port))
    return ExitCode.OK


async def _serve_hosted(args: argparse.Namespace, host: ProcessHost, trial: HostedTrial, port: int) -> None:
    running = await serve_gateway(compose.gateway(cast(GatewayRegistry, host)), port)
    spec, token = trial.spec, trial.token
    payload: dict[str, object] = {
        "hub": running.url,
        "token": token,
        "model_base_url": f"{running.url}/t/{token}/v1",
        "model": spec.model,
        "run_id": spec.run_id,
        "task": spec.task,
        "subject": spec.subject,
        "era": spec.era,
        "mode": spec.mode.value,
        "state": str(trial.state),
        "cassette": trial.info.cassette_dir,
    }
    text = [f"{name}: {escape_control(str(value))}" for name, value in payload.items()]
    emit(args, payload, "\n".join(text))
    sys.stdout.flush()
    await running.task


def proxy(args: argparse.Namespace) -> ExitCode:
    argv = [str(a) for a in args.server_command]
    if argv[:1] == ["--"]:
        argv = argv[1:]
    if not argv:
        raise ConfigError("usage: flightdeck proxy --hub URL --token T -- <tool server command>")
    config_path = _config_path(args)
    options = ProxyOptions(
        command=tuple(argv),
        hub_url=str(args.hub),
        token=str(args.token),
        session_factory=tool_sessions(lambda: tool_side_parts(config_path)),
    )
    outcome = cast(Callable[[ProxyOptions], object], compose.component("run_proxy"))(options)
    if inspect.isawaitable(outcome):
        outcome = asyncio.run(_awaited(outcome))
    return ExitCode(outcome) if isinstance(outcome, int) else ExitCode.OK


def tool_side_parts(config_path: Path) -> ToolSideParts:
    """The proxy's tool pipeline parts, from the same configuration (and so the same
    redaction salt and fault plans) as the gateway's."""
    config = compose.load_config(config_path)
    paths = compose.Paths.of(config, config_path)
    redact = compose.redactor(config, paths.base)
    compose.start_logging(config, paths, redact)
    tasks = {task.id: task for task in compose.load_suite(config).tasks()}
    return ToolSideParts(
        pipeline=cast(PipelineFactory, compose.component("pipeline")),
        transport_upstream=cast(TransportUpstreamFactory, compose.component("transport_upstream")),
        proxy=cast(ProxySessionFactory, compose.component("proxy_session")),
        session=cast(TrajectorySessionFactory, compose.component("session")),
        noop_policy=cast(Callable[[], Interceptor], compose.component("noop_policy"))(),
        cassette_stage=cast(Callable[[], CassetteStageFactory], compose.component("cassette_stage"))(),
        replay_upstream=cast(Callable[[], Upstream], compose.component("replay_upstream")),
        fault_stage=cast(FaultStageFactory, compose.component("fault_stage")),
        schedule=cast(FaultScheduleFactory, compose.component("schedule")),
        tool_renderer=cast(RendererFactory, compose.component("tool_renderer")),
        redactor=redact,
        plans=compose.DirectoryPlans(paths.fault_plans),
        spool=FileDraftSpool,
        reader_at=_reader_at,
        era_of_task=lambda task_id: era_of(_task_of(tasks, task_id).era),
    )


def _task_of(tasks: Mapping[str, TaskLike], task_id: str) -> TaskLike:
    try:
        return tasks[task_id]
    except KeyError:
        raise ConfigError(f"the suite has no task {task_id!r}") from None


def _reader_at(directory: Path) -> TrajectoryReader:
    root, ref = locate(directory)
    return compose.cassette_store(root).reader(ref)


async def _awaited(value: object) -> object:
    return await cast("asyncio.Future[object]", value)
