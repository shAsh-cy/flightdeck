"""``flightdeck gate`` without the composition: cli/compose.py supplies the deps.

Exit codes (contracts.exit_codes.ExitCode): 0 pass, 1 regression, 2
inconclusive, 3 error, 64 usage. argparse's own exit status 2 would collide
with "inconclusive", so parse errors are turned into 64 here.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn, Protocol

import msgspec

from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.config import GateConfig
from flightdeck.contracts.errors import FlightdeckError
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.contracts.ports import TrialExecutor
from flightdeck.contracts.results import Decision, GateReport, GateResult, Strategy
from flightdeck.gate.content_key import SuiteInputs, content_key
from flightdeck.gate.errors import MutantsFileError
from flightdeck.gate.factory import build_strategy
from flightdeck.gate.keys import gate_keys
from flightdeck.gate.mutant_runner import Discard, MutantRunner, SuiteHeader, WorkerLauncher, load_report
from flightdeck.gate.mutant_sample import draw_sample, sample_differences
from flightdeck.gate.mutants import Change, load_changes
from flightdeck.gate.scenario_trials import ScenarioRecorder, ScenarioTrial
from flightdeck.gate.settings import GateSettings

EXIT_FOR: dict[Decision, ExitCode] = {
    Decision.PASS: ExitCode.OK,
    Decision.REGRESSION: ExitCode.REGRESSION,
    Decision.INCONCLUSIVE: ExitCode.INCONCLUSIVE,
    Decision.ERROR: ExitCode.ERROR,
}


@dataclass(frozen=True, slots=True, kw_only=True)
class Comparison:
    """The two sides of one gate run, named as ``executor`` names them. The names differ
    even when both sides are versions of one agent."""

    executor: TrialExecutor
    baseline: str
    candidate: str
    source: str
    """Where the baseline's outcomes come from; the result's reason ends with it."""


class GateDeps(Protocol):
    @property
    def config(self) -> GateConfig: ...

    @property
    def simulated(self) -> bool:
        """True when the configured provider is the simulated model."""
        ...

    def comparison(self, mode: Mode, baseline: str, candidate: str) -> Comparison:
        """Both agents, as named on the command line, ready to be compared. Raises
        ConfigError when there is no fair baseline."""
        ...

    def task_ids(self) -> Sequence[str]: ...

    def output(self, text: str) -> None: ...


class MutantDeps(Protocol):
    @property
    def config(self) -> GateConfig: ...

    @property
    def simulated(self) -> bool: ...

    @property
    def repo_root(self) -> Path: ...

    @property
    def launcher(self) -> WorkerLauncher: ...

    @property
    def worker_factory(self) -> str:
        """Import string of the worker factory (flightdeck.gate.worker)."""
        ...

    @property
    def scenarios(self) -> Mapping[str, str]:
        """Change id to the curated scenario drawn from that change's run."""
        ...

    @property
    def inputs(self) -> SuiteInputs:
        """What the rows depend on besides the changes (gate.content_key)."""
        ...

    @property
    def discard(self) -> Discard:
        """Removes the changes' recordings before a run from scratch."""
        ...

    def scenario_trials(self) -> Sequence[ScenarioTrial]:
        """Trials curated scenarios need beyond the gate's own keys."""
        ...

    def output(self, text: str) -> None: ...


class UsageError(FlightdeckError):
    """Invalid command-line arguments."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise UsageError(message)


def _gate_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="flightdeck gate", add_help=False)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument(
        "--strategy", choices=[s.value for s in Strategy], default=Strategy.SEQUENTIAL_IMPACT.value
    )
    # Every mode is accepted here so that a forbidden one is refused by the gate
    # settings with a clear message rather than by argparse.
    parser.add_argument("--mode", choices=[m.value for m in Mode], default=Mode.REPLAY_THEN_LIVE.value)
    parser.add_argument("--json", action="store_true")
    return parser


def error_document(error: FlightdeckError) -> str:
    """The JSON a failed command prints (docs/CLI.md, Exit codes)."""
    return json.dumps({"error": type(error).__name__, "message": str(error)}, sort_keys=True)


def run_gate(args: Sequence[str], deps: GateDeps) -> ExitCode:
    try:
        parsed = _gate_parser().parse_args(args)
    except UsageError as error:
        deps.output(error_document(error) if "--json" in args else f"usage error: {error}")
        return ExitCode.USAGE
    try:
        result = asyncio.run(_decide(parsed, deps))
    except FlightdeckError as error:
        deps.output(error_document(error) if parsed.json else f"error: {error}")
        return ExitCode.ERROR
    deps.output(msgspec.json.encode(result).decode() if parsed.json else summary_line(result))
    return EXIT_FOR[result.decision]


async def _decide(parsed: argparse.Namespace, deps: GateDeps) -> GateResult:
    config = deps.config
    mode = Mode(parsed.mode)
    settings = GateSettings.from_config(config, mode=mode, simulated=deps.simulated)
    keys = gate_keys(deps.task_ids(), config.fault_plans, seed=config.seed, trials=config.trials_per_key)
    strategy = build_strategy(Strategy(parsed.strategy), settings)
    sides = deps.comparison(mode, parsed.baseline, parsed.candidate)
    result = await strategy.decide(sides.executor, sides.baseline, sides.candidate, keys)
    return msgspec.structs.replace(result, reason=f"{result.reason}; {sides.source}")


def summary_line(result: GateResult) -> str:
    return (
        f"{result.decision}: {result.strategy}, {result.trials} candidate trials, "
        f"{result.tokens} tokens; {result.reason}"
    )


def _mutants_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="flightdeck gate --mutants", add_help=False)
    parser.add_argument("--mutants", action="store_true", required=True)
    parser.add_argument("--tier", type=int, choices=[1, 2], default=1)
    parser.add_argument("--file", type=Path, default=Path("mutants/mutants.toml"))
    parser.add_argument("--out", type=Path, default=Path("results/mutants.json"))
    parser.add_argument("--committed", type=Path, default=Path("results/mutants.json"))
    parser.add_argument("--seconds-per-trial", type=float, default=1.0)
    parser.add_argument("--jobs", type=_at_least_one, default=1)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--resume", action="store_true", help="accepted for clarity; runs always resume")
    kind = parser.add_mutually_exclusive_group()
    kind.add_argument("--fresh", dest="run", action="store_const", const=_fresh, default=_reuse)
    kind.add_argument("--sample", type=int)
    kind.add_argument("--record-scenarios", dest="run", action="store_const", const=_scenarios)
    return parser


def _at_least_one(text: str) -> int:
    value = int(text)
    if value < 1:
        raise ValueError(text)
    return value


def run_mutants(args: Sequence[str], deps: MutantDeps) -> ExitCode:
    """The mutant suite. By default every change of the tier under every strategy, reusing
    the rows of ``--out`` that were measured on the same inputs; ``--fresh`` reuses none,
    ``--sample SEED`` runs a few changes again and compares them with ``--committed``, and
    ``--record-scenarios`` only records the trials curated scenarios need."""
    try:
        parsed = _mutants_parser().parse_args(args)
    except UsageError as error:
        deps.output(f"usage error: {error}")
        return ExitCode.USAGE
    run: SuiteCommand = parsed.run if parsed.sample is None else _sample
    try:
        return run(parsed, deps, load_changes(deps.repo_root / parsed.file))
    except FlightdeckError as error:
        deps.output(f"error: {error}")
        return ExitCode.ERROR


type SuiteCommand = Callable[[argparse.Namespace, MutantDeps, Sequence[Change]], ExitCode]


def _runner(parsed: argparse.Namespace, deps: MutantDeps, changes: Sequence[Change]) -> MutantRunner:
    config = deps.config
    selected = [change for change in changes if change.tier <= parsed.tier]
    header = SuiteHeader(
        tier=parsed.tier,
        simulated=deps.simulated,
        alpha=config.alpha,
        beta=config.beta,
        min_effect=config.min_effect,
        budget_trials=config.budget_trials,
        command=f"flightdeck gate --mutants --tier {parsed.tier}",
        content_key=content_key(deps.inputs, selected),
    )
    return MutantRunner(
        launcher=deps.launcher,
        repo_root=deps.repo_root,
        results_path=deps.repo_root / parsed.out,
        factory=deps.worker_factory,
        header=header,
        output=deps.output,
        seconds_per_trial=parsed.seconds_per_trial,
        scenarios=deps.scenarios,
        jobs=parsed.jobs,
        discard=deps.discard,
    )


def _reuse(parsed: argparse.Namespace, deps: MutantDeps, changes: Sequence[Change]) -> ExitCode:
    report = _runner(parsed, deps, changes).run(changes, list(Strategy))
    return _finish_suite(parsed, deps, changes, report)


def _fresh(parsed: argparse.Namespace, deps: MutantDeps, changes: Sequence[Change]) -> ExitCode:
    report = _runner(parsed, deps, changes).run_fresh(changes, list(Strategy))
    return _finish_suite(parsed, deps, changes, report)


def _finish_suite(
    parsed: argparse.Namespace, deps: MutantDeps, changes: Sequence[Change], report: GateReport
) -> ExitCode:
    # The curated scenarios are drawn from the published Tier 1 recordings.
    ids = {change.id for change in changes} if parsed.tier == 1 else set()
    missing = [t for t in deps.scenario_trials() if not t.recorded and t.change in ids]
    _recorder(deps).record(changes, missing)
    if parsed.json:
        deps.output(msgspec.json.encode(report).decode())
    return ExitCode.OK


def _scenarios(parsed: argparse.Namespace, deps: MutantDeps, changes: Sequence[Change]) -> ExitCode:  # noqa: ARG001 - a SuiteCommand
    _recorder(deps).record(changes, deps.scenario_trials())
    return ExitCode.OK


def _recorder(deps: MutantDeps) -> ScenarioRecorder:
    return ScenarioRecorder(deps.launcher, deps.repo_root, deps.worker_factory, deps.output)


def _sample(parsed: argparse.Namespace, deps: MutantDeps, changes: Sequence[Change]) -> ExitCode:
    committed_path = deps.repo_root / parsed.committed
    committed = load_report(committed_path)
    if committed is None:
        raise MutantsFileError(f"no results at {parsed.committed} to compare a sample with")
    sample = draw_sample([c for c in changes if c.tier <= parsed.tier], committed, parsed.sample)
    deps.output(f"sample of seed {parsed.sample}: {', '.join(change.id for change in sample)}")
    runner = _runner(parsed, deps, changes)
    if committed.content_key != runner.header.content_key:
        deps.output(f"note: {parsed.committed} was measured on other inputs than this tree")
    measured = runner.run_fresh(sample, list(Strategy))
    differences = sample_differences(committed, measured)
    for line in differences:
        deps.output(f"differs: {line}")
    deps.output(f"{len(measured.rows)} rows run again, {len(differences)} differences")
    return ExitCode.FOUND_PROBLEMS if differences else ExitCode.OK
