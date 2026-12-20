"""``flightdeck gate`` without the composition: cli/compose.py supplies the deps.

Exit codes (contracts.exit_codes.ExitCode): 0 pass, 1 regression, 2
inconclusive, 3 error, 64 usage. argparse's own exit status 2 would collide
with "inconclusive", so parse errors are turned into 64 here.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import NoReturn, Protocol

import msgspec

from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.config import GateConfig
from flightdeck.contracts.errors import FlightdeckError
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.contracts.ports import TrialExecutor
from flightdeck.contracts.results import Decision, GateResult, Strategy
from flightdeck.gate.factory import build_strategy
from flightdeck.gate.keys import gate_keys
from flightdeck.gate.mutant_runner import MutantRunner, SuiteHeader, WorkerLauncher
from flightdeck.gate.mutants import load_changes
from flightdeck.gate.settings import GateSettings

EXIT_FOR: dict[Decision, ExitCode] = {
    Decision.PASS: ExitCode.OK,
    Decision.REGRESSION: ExitCode.REGRESSION,
    Decision.INCONCLUSIVE: ExitCode.INCONCLUSIVE,
    Decision.ERROR: ExitCode.ERROR,
}


class GateDeps(Protocol):
    @property
    def config(self) -> GateConfig: ...

    @property
    def simulated(self) -> bool:
        """True when the configured provider is the simulated model."""
        ...

    def executor(self, mode: Mode) -> TrialExecutor: ...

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


def run_gate(args: Sequence[str], deps: GateDeps) -> ExitCode:
    try:
        parsed = _gate_parser().parse_args(args)
    except UsageError as error:
        deps.output(f"usage error: {error}")
        return ExitCode.USAGE
    try:
        result = asyncio.run(_decide(parsed, deps))
    except FlightdeckError as error:
        deps.output(f"error: {error}")
        return ExitCode.ERROR
    deps.output(msgspec.json.encode(result).decode() if parsed.json else summary_line(result))
    return EXIT_FOR[result.decision]


async def _decide(parsed: argparse.Namespace, deps: GateDeps) -> GateResult:
    config = deps.config
    mode = Mode(parsed.mode)
    settings = GateSettings.from_config(config, mode=mode, simulated=deps.simulated)
    keys = gate_keys(deps.task_ids(), config.fault_plans, seed=config.seed, trials=config.trials_per_key)
    strategy = build_strategy(Strategy(parsed.strategy), settings)
    return await strategy.decide(deps.executor(mode), parsed.baseline, parsed.candidate, keys)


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
    parser.add_argument("--seconds-per-trial", type=float, default=1.0)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--resume", action="store_true", help="accepted for clarity; runs always resume")
    return parser


def run_mutants(args: Sequence[str], deps: MutantDeps) -> ExitCode:
    """Every change of the tier under every strategy, appended to ``--out``."""
    try:
        parsed = _mutants_parser().parse_args(args)
    except UsageError as error:
        deps.output(f"usage error: {error}")
        return ExitCode.USAGE
    config = deps.config
    header = SuiteHeader(
        tier=parsed.tier,
        simulated=deps.simulated,
        alpha=config.alpha,
        beta=config.beta,
        min_effect=config.min_effect,
        budget_trials=config.budget_trials,
        command=f"flightdeck gate --mutants --tier {parsed.tier}",
    )
    runner = MutantRunner(
        launcher=deps.launcher,
        repo_root=deps.repo_root,
        results_path=deps.repo_root / parsed.out,
        factory=deps.worker_factory,
        header=header,
        output=deps.output,
        seconds_per_trial=parsed.seconds_per_trial,
        scenarios=deps.scenarios,
    )
    try:
        report = runner.run(load_changes(deps.repo_root / parsed.file), list(Strategy))
    except FlightdeckError as error:
        deps.output(f"error: {error}")
        return ExitCode.ERROR
    if parsed.json:
        deps.output(msgspec.json.encode(report).decode())
    return ExitCode.OK
