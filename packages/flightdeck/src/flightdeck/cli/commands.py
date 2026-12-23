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
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol, cast

import msgspec

from flightdeck.cli import compose
from flightdeck.cli.args import ADDERS
from flightdeck.cli.diffview import TrajectoryDiff, locate
from flightdeck.cli.doctor import run_checks
from flightdeck.cli.escape import escape_control
from flightdeck.cli.labels import MIN_OWNER_LABELS, normalise, paired, read_judge_labels, read_labels
from flightdeck.cli.uiserve import StaticSite
from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.config import ProviderConfig, RedactionConfig
from flightdeck.contracts.errors import ConfigError, FlightdeckError, QuotaExhaustedError
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.contracts.ports import (
    CassetteStore,
    TrialKey,
)
from flightdeck.contracts.results import GateReport
from flightdeck.gateway.server import serve_gateway
from flightdeck.proxy.http_main import HttpProxyOptions, Listening
from flightdeck.proxy.main import ProxyOptions
from flightdeck.report.cassettes import cassette_dirs
from flightdeck.report.judge import (
    JudgeFile,
    JudgeRun,
    JudgeStatus,
    estimate_seconds,
    judge_items,
    judge_settings,
    read_judge_file,
    resume_entries,
    to_judge,
)
from flightdeck.runner.batch import Batch
from flightdeck.runner.experiment import (
    ResultsFile,
    estimate_duration,
    format_duration,
    open_run,
    results_path,
    run_experiment,
)
from flightdeck.runner.fidelity import FidelityContext, is_clean, replay_corpus
from flightdeck.runner.hosted import HostedTrial, ProcessHost
from flightdeck.runner.plan import e1_corpus, experiment, grid
from flightdeck.runner.spec import TrialSpec
from flightdeck.runner.store import NewRun, RunKind, RunRow
from flightdeck_core.local_callers import AsgiApp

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


def _escaped_line(text: str) -> None:
    _line(escape_control(text))


def note(args: argparse.Namespace, text: str) -> None:
    """Progress for people: stderr with --json so stdout stays one JSON document."""
    stream = sys.stderr if getattr(args, "json", False) else sys.stdout
    stream.write(text + "\n")


def run_boundary(handler: Callable[[argparse.Namespace], ExitCode], args: argparse.Namespace) -> ExitCode:
    """The process boundary: typed errors become exit codes with a message."""
    try:
        return handler(args)
    except NotImplementedYetError as exc:
        emit(args, {"error": "not_implemented", "message": str(exc)}, f"error: {escape_control(str(exc))}")
        return ExitCode.ERROR
    except QuotaExhaustedError as exc:
        stopped = f"stopped: {escape_control(str(exc))}; rerun with --resume"
        emit(args, {"error": "quota_exhausted", "message": str(exc)}, stopped)
        return ExitCode.RESUMABLE
    except FlightdeckError as exc:
        emit(args, {"error": type(exc).__name__, "message": str(exc)}, f"error: {escape_control(str(exc))}")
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
        "corpus": getattr(args, "corpus", None) or compose.BASELINE_CORPUS,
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
    errored = asm.store.errored_count(run_row.run_id)
    payload: dict[str, object] = {
        "run_id": run_row.run_id,
        "experiment": defn.id,
        "trials": summary.total,
        "resumed_from": summary.skipped,
        "errored": errored,
        "results": str(out.path),
        "estimate": msgspec.to_builtins(estimate),
    }
    text = f"{defn.id}: {summary.total} trials in {run_row.run_id}, results in {out.path}"
    retry = f"; {errored} errored, rerun with --resume to run them again" if errored else ""
    emit(args, payload, text + retry)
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
        return mutants(args)
    if args.baseline is None or args.candidate is None:
        raise ConfigError("gate needs --baseline and --candidate, or --mutants")
    entry = cast(GateEntryPoint, compose.component("run_gate"))
    corpus = args.corpus
    if corpus is None:
        config = compose.load_config(_config_path(args))
        corpus, _ = compose.baseline_corpus(config, str(args.provider), args.model)
    # JSON is escaped by its encoder; a text line may quote a recorded or configured value.
    output = _line if args.json else _escaped_line
    deps = compose.GateDeps(compose.assemble(_request(args, corpus=str(corpus))), output=output)
    with deps.store:
        return ExitCode(entry(gate_argv(args), deps))


CALIBRATION_TRIALS = 4
"""Live trials timed when calibration.json has no figure for the provider."""


def mutants_out(tier: int) -> str:
    """Tier 1 is the published table; tier 2 has other gate settings and its own file."""
    return "results/mutants.json" if tier == 1 else f"results/mutants-tier{tier}.json"


def mutants(args: argparse.Namespace) -> ExitCode:
    """``gate --mutants``: every change of the tier under every strategy (E2), with the
    progress and the estimate on stderr under --json and a summary as the document."""
    config_path = _config_path(args)
    config = compose.load_config(config_path)
    compose.ensure_baseline(config, config_path, str(args.provider))
    paths = compose.Paths.of(config, config_path)
    seconds = seconds_per_trial(args, paths)
    committed = mutants_out(int(args.tier))
    sampling = args.sample is not None
    sample = paths.local / "mutant-sample"
    out = _relative_to(sample / "mutants.json", paths.base) if sampling else committed
    recordings = sample / "cassettes" if sampling else compose.mutant_recordings(paths, int(args.tier))
    argv = ["--mutants", "--tier", str(args.tier), "--out", out, "--seconds-per-trial", f"{seconds:g}"]
    argv += ["--committed", committed, *suite_argv(args)]
    deps = compose.MutantDeps(
        config_path, config, str(args.provider), int(args.workers), recordings,
        output=lambda text: note(args, text),
    )  # fmt: skip
    entry = cast(GateEntryPoint, compose.component("run_mutants"))
    code = ExitCode(entry(argv, deps))
    if code is ExitCode.FOUND_PROBLEMS:
        emit(
            args, {"error": "sample_differs", "results": out}, f"the sample in {out} differs from {committed}"
        )
    elif code is not ExitCode.OK:
        # The reason went to stderr through deps.output; stdout still gets one document.
        emit(args, {"error": "mutants_failed", "results": out}, f"stopped; finished rows are in {out}")
    elif args.record_scenarios:
        emit(args, {"results": None, "scenarios": "recorded"}, "scenario trials recorded")
    else:
        emit(args, mutants_summary(deps.repo_root / out, out), f"mutant results in {out}")
    return code


def suite_argv(args: argparse.Namespace) -> list[str]:
    """How to run the suite, for flightdeck.gate.cli_entry: by default reusing rows."""
    argv = ["--jobs", str(args.jobs)]
    if args.sample is not None:
        return [*argv, "--sample", str(args.sample)]
    chosen = (("--fresh", args.fresh), ("--record-scenarios", args.record_scenarios))
    return argv + [flag for flag, on in chosen if on]


def mutants_summary(path: Path, label: str) -> dict[str, object]:
    report = msgspec.json.decode(path.read_bytes(), type=GateReport)
    return {
        "results": label,
        "tier": report.tier,
        "rows": len(report.rows),
        "strategies": [msgspec.to_builtins(s) for s in report.strategies],
    }


def seconds_per_trial(args: argparse.Namespace, paths: compose.Paths) -> float:
    """From calibration.json, or measured on a few live trials and then saved there."""
    provider = str(args.provider)
    calibration = compose.load_calibration(paths.calibration) or {}
    if provider in calibration:
        return calibration[provider]
    note(args, f"calibrating: timing {CALIBRATION_TRIALS} live trials with {provider}")
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        asm = compose.assemble(_request(args), compose.cassette_store(root))
        with asm.store:
            task = sorted(asm.factory.tasks)[0]
            keys = grid([task], ["clean"], CALIBRATION_TRIALS)
            specs = [asm.factory.spec("calibration", key, Mode.RECORD) for key in keys]
            # The CLI is the process boundary that may read a wall clock.
            start = time.perf_counter()
            asyncio.run(_run_all(asm, specs))
            seconds = (time.perf_counter() - start) / CALIBRATION_TRIALS
    compose.save_calibration(paths.calibration, provider, seconds)
    return seconds


async def _run_all(asm: compose.Assembly, specs: Sequence[TrialSpec]) -> None:
    for spec in specs:
        await asm.harness.run_one(spec)


def report(args: argparse.Namespace) -> ExitCode:
    entry = cast(EntryPoint, compose.component("run_report"))
    return ExitCode(entry(args, compose.report_deps(_config_path(args))))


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
    judged = read_judge_labels(Path(str(args.judge)))
    owner_side, judge_side = paired(owner, normalise(judged.labels))
    unparseable = sum(label.trajectory_id in judged.unparseable for label in owner)
    if len(owner_side) < MIN_OWNER_LABELS:
        raise ConfigError(
            f"the judge labelled {len(owner_side)} of the owner's trajectories "
            f"({unparseable} answers unparseable); need {MIN_OWNER_LABELS}"
        )
    kappa = cast(Callable[[Sequence[str], Sequence[str]], float], compose.component("cohen_kappa"))
    value = float(kappa(owner_side, judge_side))
    payload: dict[str, object] = {"kappa": value, "n": len(owner_side)}
    payload |= {"judge_unparseable": unparseable, "prompt_id": judged.prompt_id}
    text = f"Cohen's kappa {value:.3f} over {len(owner_side)} trajectories ({judged.prompt_id})"
    emit(
        args, payload, text + (f"; {unparseable} judge answers unparseable, left out" if unparseable else "")
    )
    return ExitCode.OK


JUDGE_FILE = "judge-labels.json"


def judge(args: argparse.Namespace) -> ExitCode:
    """Label the labelling set with a model; the file is saved after every answer."""
    if int(args.limit) < 1:
        raise ConfigError("--limit must be at least 1")
    config_path = _config_path(args)
    config = compose.load_config(config_path)
    paths = compose.Paths.of(config, config_path)
    out = Path(str(args.out)) if args.out is not None else paths.local / JUDGE_FILE
    if out.exists() and not args.resume:
        raise ConfigError(f"{out} exists; pass --resume to continue it, or choose another --out")
    items = judge_items(cassette_dirs(paths.cassettes / str(args.corpus)), int(args.limit))
    if not items:
        raise ConfigError(f"corpus {args.corpus!r} has no recorded trajectories")
    chosen = compose.judge_config(config, str(args.provider), args.model)
    settings = judge_settings(str(args.provider), chosen, str(args.corpus))
    done = resume_entries(read_judge_file(out) if out.exists() else None, settings)
    pending = to_judge(items, done)
    _judge_estimate(args, paths, chosen, len(pending))
    # Built last: JudgeRun.run closes it, so nothing that can fail may come between.
    run = JudgeRun(
        provider=compose.hosted_provider(config, paths, str(args.provider), chosen),
        settings=settings,
        timer=time.perf_counter,  # the CLI is the process boundary that may read a clock
        save=lambda judged: compose.write_json(out, msgspec.to_builtins(judged)),
        progress=lambda text: note(args, escape_control(text)),
    )
    result = asyncio.run(run.run(pending, done))
    _save_judge_calibration(paths, str(args.provider), result, {item.trajectory_id for item in pending})
    return _judge_report(args, result, out, len(pending))


def _judge_estimate(
    args: argparse.Namespace, paths: compose.Paths, chosen: ProviderConfig, calls: int
) -> None:
    known = compose.load_calibration(paths.calibration, compose.JUDGE_CALIBRATION) or {}
    per_call = known.get(str(args.provider))
    count = f"{calls} judge call{'' if calls == 1 else 's'}"
    if per_call is None:
        note(args, f"{count}; no calibration for {args.provider} yet, so no estimate")
        return
    seconds = estimate_seconds(calls, per_call, chosen.limits)
    note(args, f"estimated duration: {format_duration(seconds)} for {count} (calibration)")


def _save_judge_calibration(paths: compose.Paths, provider: str, result: JudgeFile, asked: set[str]) -> None:
    timings = [
        e.seconds for e in result.entries if e.trajectory_id in asked and e.status is not JudgeStatus.ERROR
    ]
    if timings:
        compose.save_calibration(
            paths.calibration, provider, sum(timings) / len(timings), compose.JUDGE_CALIBRATION
        )


def _judge_report(args: argparse.Namespace, result: JudgeFile, out: Path, asked: int) -> ExitCode:
    counts = Counter(entry.status for entry in result.entries)
    payload: dict[str, object] = {
        "out": str(out),
        "prompt_id": result.settings.prompt_id,
        "model": result.settings.model,
        "asked": asked,
        "labelled": counts[JudgeStatus.LABELLED],
        "unparseable": counts[JudgeStatus.UNPARSEABLE],
        "errors": counts[JudgeStatus.ERROR],
    }
    if counts[JudgeStatus.ERROR]:
        payload = {"error": "judge_incomplete", "message": "rerun with --resume to retry them"} | payload
        emit(args, payload, f"{counts[JudgeStatus.ERROR]} calls failed; rerun with --resume ({out})")
        return ExitCode.ERROR
    text = f"judge labels in {out}: {payload['labelled']} labelled, {payload['unparseable']} unparseable"
    emit(args, payload, text)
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
        f"fork is planned (P2) and not implemented; {args.trajectory} was not changed"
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
        host = compose.process_host(asm, run_row.run_id)
        trial = host.open(asm.factory.spec(run_row.run_id, key, mode))
        port = int(args.port) if args.port is not None else asm.config.gateway.port
        asyncio.run(_serve_hosted(args, host, trial, port))
    return ExitCode.OK


async def _serve_hosted(args: argparse.Namespace, host: ProcessHost, trial: HostedTrial, port: int) -> None:
    running = await serve_gateway(compose.hosted_gateway(host), port)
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
    if args.upstream is not None:
        if argv:
            raise ConfigError("give either --upstream URL or -- <tool server command>, not both")
        return _http_proxy(args)
    if args.port is not None:
        raise ConfigError("--port applies only with --upstream")
    if not argv:
        raise ConfigError(
            "usage: flightdeck proxy --hub URL --token T (-- <tool server command> | --upstream URL)"
        )
    config_path = _config_path(args)
    options = ProxyOptions(
        command=tuple(argv),
        hub_url=str(args.hub),
        token=str(args.token),
        session_factory=compose.proxy_sessions(config_path),
    )
    return _run_proxy_component("run_proxy", options)


def _http_proxy(args: argparse.Namespace) -> ExitCode:
    """Front a Streamable HTTP server: listen on 127.0.0.1 until interrupted."""

    async def until_interrupted(listening: Listening) -> None:
        payload: dict[str, object] = {"url": listening.url, "upstream": str(args.upstream)}
        emit(args, payload, f"url: {escape_control(listening.url)}")
        sys.stdout.flush()
        await listening.task

    options = HttpProxyOptions(
        upstream_url=str(args.upstream),
        hub_url=str(args.hub),
        token=str(args.token),
        port=int(args.port) if args.port is not None else 0,
        session_factory=compose.http_proxy_sessions(_config_path(args)),
        serve=_serve_loopback,
        until=until_interrupted,
    )
    return _run_proxy_component("run_http_proxy", options)


async def _serve_loopback(app: AsgiApp, port: int, /) -> Listening:
    return await serve_gateway(app, port)


def _run_proxy_component(name: str, options: object) -> ExitCode:
    outcome = cast(Callable[[object], object], compose.component(name))(options)
    if inspect.isawaitable(outcome):
        outcome = asyncio.run(_awaited(outcome))
    return ExitCode(outcome) if isinstance(outcome, int) else ExitCode.OK


async def _awaited(value: object) -> object:
    return await cast("asyncio.Future[object]", value)
