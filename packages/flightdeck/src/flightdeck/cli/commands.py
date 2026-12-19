"""Subcommand handlers. Phase 0 stubs: each reports that it is not implemented.

Workstream W6 replaces the bodies; the names, the arguments added in
``add_arguments`` and the exit codes are the contract.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable

from flightdeck.contracts.errors import FlightdeckError
from flightdeck.contracts.exit_codes import ExitCode


class NotImplementedYetError(FlightdeckError):
    """A subcommand that exists in the interface but has no implementation yet."""


def add_arguments(name: str, parser: argparse.ArgumentParser) -> None:
    """Per-subcommand arguments. Kept here so main.py stays a table."""
    adders: dict[str, Callable[[argparse.ArgumentParser], None]] = {}
    adder = adders.get(name)
    if adder is not None:
        adder(parser)


def emit(args: argparse.Namespace, payload: dict[str, object], text: str) -> None:
    """Print ``payload`` as JSON with --json, otherwise ``text``."""
    if getattr(args, "json", False):
        sys.stdout.write(json.dumps(payload, sort_keys=True) + "\n")
    else:
        sys.stdout.write(text + "\n")


def run_boundary(handler: Callable[[argparse.Namespace], ExitCode], args: argparse.Namespace) -> ExitCode:
    """The process boundary: typed errors become exit codes with a message."""
    try:
        return handler(args)
    except NotImplementedYetError as exc:
        emit(args, {"error": "not_implemented", "message": str(exc)}, f"error: {exc}")
        return ExitCode.ERROR
    except FlightdeckError as exc:
        emit(args, {"error": type(exc).__name__, "message": str(exc)}, f"error: {exc}")
        return ExitCode.ERROR


def _stub(name: str) -> Callable[[argparse.Namespace], ExitCode]:
    def handler(_args: argparse.Namespace) -> ExitCode:
        raise NotImplementedYetError(f"'{name}' is not implemented yet")

    handler.__name__ = name.replace("-", "_")
    return handler


doctor = _stub("doctor")
record = _stub("record")
replay = _stub("replay")
run = _stub("run")
gate = _stub("gate")
diff = _stub("diff")
report = _stub("report")
gc = _stub("gc")
scan = _stub("scan")
label_export = _stub("label-export")
judge_agreement = _stub("judge-agreement")
fork = _stub("fork")
ui = _stub("ui")
gateway = _stub("gateway")
proxy = _stub("proxy")
