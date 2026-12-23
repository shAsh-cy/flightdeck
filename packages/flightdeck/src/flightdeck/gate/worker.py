"""Gate worker: runs one strategy for one change in its own process.

    python -m flightdeck.gate.worker --factory MODULE:CALLABLE --change M01
        (--strategy sequential | --trial JSON) [--overrides JSON]

The mutant runner starts it with the patched copy of subjects/src first on
PYTHONPATH, so ``flightdeck_subjects`` resolves to the patched code. The worker
builds everything else through ``--factory``, an import string naming a callable
that takes a WorkerSpec and returns WorkerDeps (cli/compose.py provides the
real one). It prints the GateResult as JSON on stdout. With ``--trial`` it runs one
candidate trial instead, for a scenario the gate's own keys do not reach, and prints
its TrialRecord.

Because this process imports the patched subjects, any baseline trial it runs
live would run patched code. Baseline outcomes must therefore come from the
recorded corpus (TrialExecutor.recorded); the factory is responsible for that.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import logging
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, cast

import msgspec

from flightdeck.contracts.cassette import Verdict
from flightdeck.contracts.errors import ConfigError, FlightdeckError
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.contracts.ports import TrialExecutor, TrialKey, TrialRecord
from flightdeck.contracts.results import GateResult, Strategy
from flightdeck.gate.errors import GateError
from flightdeck.gate.factory import build_strategy
from flightdeck.gate.masking import MaskingAudit
from flightdeck.gate.settings import GateSettings

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class WorkerSpec:
    change: str
    strategy: Strategy | None
    """None when the worker records a single trial rather than deciding."""
    overrides: Mapping[str, object]


class WorkerDeps(Protocol):
    @property
    def executor(self) -> TrialExecutor: ...

    @property
    def settings(self) -> GateSettings: ...

    @property
    def baseline(self) -> str: ...

    @property
    def candidate(self) -> str: ...

    @property
    def keys(self) -> Sequence[TrialKey]: ...

    @property
    def masking(self) -> MaskingAudit | None: ...


type WorkerFactory = Callable[[WorkerSpec], WorkerDeps]


def resolve_factory(target: str) -> WorkerFactory:
    """Import ``module:attribute`` and check that it is callable."""
    module_name, sep, attribute = target.partition(":")
    if not sep or not module_name or not attribute:
        raise ConfigError(f"factory must look like 'module:callable', got {target!r}")
    try:
        found = getattr(importlib.import_module(module_name), attribute)
    except (ImportError, AttributeError) as error:
        raise ConfigError(f"cannot import factory {target!r}: {error}") from error
    if not callable(found):
        raise ConfigError(f"factory {target!r} is not callable")
    return cast("WorkerFactory", found)


async def run_worker(spec: WorkerSpec, factory: WorkerFactory) -> GateResult:
    if spec.strategy is None:
        raise ConfigError("a gate run needs a strategy")
    deps = factory(spec)
    strategy = build_strategy(spec.strategy, deps.settings, deps.masking)
    return await strategy.decide(deps.executor, deps.baseline, deps.candidate, deps.keys)


async def record_trial(spec: WorkerSpec, key: TrialKey, factory: WorkerFactory) -> TrialRecord:
    """One candidate trial on ``key``. An errored trial is no recording of the change."""
    deps = factory(spec)
    record = await deps.executor.run(deps.candidate, key)
    if record.outcome.verdict not in (Verdict.PASS, Verdict.FAIL):
        raise GateError(
            f"{key.task}/{key.fault_plan}/t{key.trial} {record.outcome.verdict}: {record.outcome.error}"
        )
    return record


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m flightdeck.gate.worker")
    parser.add_argument("--factory", required=True)
    parser.add_argument("--change", required=True)
    task = parser.add_mutually_exclusive_group(required=True)
    task.add_argument("--strategy", choices=[s.value for s in Strategy])
    task.add_argument("--trial", help="a TrialKey as JSON: record this one candidate trial")
    parser.add_argument("--overrides", default="{}")
    return parser


def _work(args: argparse.Namespace) -> GateResult | TrialRecord:
    overrides = json.loads(args.overrides)
    if not isinstance(overrides, dict):
        raise ConfigError("--overrides must be a JSON object")
    factory = resolve_factory(args.factory)
    if args.trial is not None:
        try:
            key = msgspec.json.decode(args.trial, type=TrialKey)
        except msgspec.DecodeError as error:
            raise ConfigError(f"--trial is not a trial key: {error}") from error
        return asyncio.run(record_trial(WorkerSpec(args.change, None, overrides), key, factory))
    return asyncio.run(run_worker(WorkerSpec(args.change, Strategy(args.strategy), overrides), factory))


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    task = args.strategy or args.trial
    try:
        result = _work(args)
    except (FlightdeckError, json.JSONDecodeError) as error:
        sys.stderr.write(f"gate worker {args.change} {task}: {error}\n")
        return ExitCode.ERROR
    except Exception:  # process boundary: log with context, turn into an exit code
        log.exception("gate worker %s %s failed", args.change, task)
        return ExitCode.ERROR
    sys.stdout.write(msgspec.json.encode(result).decode() + "\n")
    return ExitCode.OK


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    sys.exit(main())
