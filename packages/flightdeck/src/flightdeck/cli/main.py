"""Entry point for the ``flightdeck`` command.

Argument parsing only. Each subcommand is a function in cli/commands.py that
receives the parsed namespace and returns an ExitCode. Exit codes are listed in
docs/CLI.md and in flightdeck.contracts.exit_codes.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from typing import Final

from flightdeck.cli import commands
from flightdeck.contracts.exit_codes import ExitCode

type Handler = Callable[[argparse.Namespace], ExitCode]

SUBCOMMANDS: Final[dict[str, tuple[str, Handler]]] = {
    "doctor": ("check the environment and print what is missing", commands.doctor),
    "record": ("record trajectories into a cassette corpus", commands.record),
    "replay": ("replay recorded trajectories strictly and report fidelity", commands.replay),
    "run": ("run trials for an experiment; --resume continues a stopped run", commands.run),
    "gate": ("compare a candidate agent with a baseline: pass, regression or inconclusive", commands.gate),
    "diff": ("align two trajectories and print the first divergence", commands.diff),
    "report": ("write site/data and, with --readme, the README results block", commands.report),
    "gc": ("prune the run store and unreferenced cassette blobs", commands.gc),
    "scan": ("scan cassettes for unredacted secrets", commands.scan),
    "label-export": ("validate and normalise a labels file exported from the UI", commands.label_export),
    "judge": ("label the labelling set's trajectories pass or fail with a model", commands.judge),
    "judge-agreement": ("Cohen's kappa between the judge and owner labels", commands.judge_agreement),
    "fork": ("replay a trajectory prefix and run the suffix live with a fault", commands.fork),
    "ui": ("serve ui/dist and site/data read-only on 127.0.0.1", commands.ui),
    "gateway": ("run the model gateway and hub on 127.0.0.1", commands.gateway),
    "proxy": ("MCP proxy: wraps a stdio tool server or fronts a Streamable HTTP one", commands.proxy),
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="flightdeck",
        description="Record, replay, fault injection and a regression gate for tool-using agents.",
    )
    parser.add_argument("--config", default="flightdeck.toml", help="path to flightdeck.toml")
    sub = parser.add_subparsers(dest="command", required=True, metavar="command")
    for name, (help_text, handler) in SUBCOMMANDS.items():
        cmd = sub.add_parser(name, help=help_text, description=help_text)
        cmd.add_argument("--json", action="store_true", help="print machine-readable JSON")
        commands.add_arguments(name, cmd)
        cmd.set_defaults(handler=handler)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(ExitCode.USAGE) if exc.code not in (0, None) else int(ExitCode.OK)
    handler: Handler = args.handler
    return int(commands.run_boundary(handler, args))


if __name__ == "__main__":
    sys.exit(main())
