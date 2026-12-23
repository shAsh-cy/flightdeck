"""Per-subcommand arguments. Documented in docs/CLI.md; kept apart from the handlers so
main.py stays a table and commands.py stays about behaviour."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import Final

from flightdeck.report.labels import LABEL_LIMIT
from flightdeck.runner.plan import EXPERIMENTS, MASTER_SEED


def _provider(parser: argparse.ArgumentParser, default: str | None = "simulated") -> None:
    parser.add_argument(
        "--provider", default=default, required=default is None, help="provider name from flightdeck.toml"
    )
    parser.add_argument("--model", help="override the provider's model id")
    parser.add_argument("--workers", type=int, default=4, help="parallel workers (default 4)")


def record(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--corpus", required=True, help="corpus name under the cassette folder")
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--all", action="store_true", help="the E1 corpus; marks the run as baseline")
    scope.add_argument("--task", help="one task id")
    parser.add_argument("--plan", default="clean", help="fault plan for --task (default clean)")
    parser.add_argument("--trials", type=int, default=1, help="trials for --task (default 1)")
    parser.add_argument(
        "--seed", type=int, default=MASTER_SEED, help=f"seed for --task (default {MASTER_SEED})"
    )
    _provider(parser)


def replay(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--corpus", required=True, help="corpus to replay")
    parser.add_argument("--all", action="store_true", required=True, help="every trajectory in the corpus")
    _provider(parser)


def run(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--experiment", required=True, choices=sorted(EXPERIMENTS))
    parser.add_argument("--resume", action="store_true", help="continue the latest unfinished run")
    _provider(parser, default=None)


def gate(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--baseline", help="baseline agent name (required without --mutants)")
    parser.add_argument("--candidate", help="candidate agent name (required without --mutants)")
    parser.add_argument(
        "--strategy", default="sequential-impact", choices=("fixed-n", "sequential", "sequential-impact")
    )
    parser.add_argument(
        "--mode", default="replay-then-live", help="replay-then-live, the only mode the gate decides in"
    )
    parser.add_argument(
        "--corpus", help="baseline corpus (default sim, or <provider>-<model> for another provider)"
    )
    parser.add_argument(
        "--mutants", action="store_true", help="run the mutant suite instead of one candidate"
    )
    parser.add_argument("--tier", type=int, choices=(1, 2), default=1, help="mutant tier (default 1)")
    parser.add_argument("--resume", action="store_true", help="continue a stopped mutant run")
    parser.add_argument("--jobs", type=int, default=1, help="mutant runs at once (default 1)")
    suite = parser.add_mutually_exclusive_group()
    suite.add_argument("--fresh", action="store_true", help="rerun every mutant, reusing no recorded row")
    suite.add_argument(
        "--sample", type=int, metavar="SEED", help="rerun a few mutants and compare with the committed rows"
    )
    suite.add_argument(
        "--record-scenarios", action="store_true", help="only record the trials curated scenarios need"
    )
    _provider(parser)


def diff(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("base", help="baseline cassette directory")
    parser.add_argument("cand", help="candidate cassette directory")


def report(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--readme", action="store_true", help="also rewrite the README results block")


def gc(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--keep", type=int, help="runs to keep per suite (default from flightdeck.toml)")


def scan(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--paths", nargs="+", required=True, help="files or folders to scan")


def label_export(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("labels", help="labels file exported from the UI")
    parser.add_argument("--out", help="output path (default <local_dir>/labels.json)")


def judge(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--corpus", default="sim", help="corpus the labelling set comes from (default sim)")
    parser.add_argument(
        "--limit", type=int, default=LABEL_LIMIT, help=f"trajectories, first by hash (default {LABEL_LIMIT})"
    )
    parser.add_argument("--out", help="judge file (default <local_dir>/judge-labels.json)")
    parser.add_argument("--resume", action="store_true", help="continue an existing judge file")
    parser.add_argument(
        "--provider", default="local", help="provider name from flightdeck.toml (default local)"
    )
    parser.add_argument("--model", help="override the provider's model id")


def judge_agreement(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("labels", help="owner labels (at least 30)")
    parser.add_argument("--judge", required=True, help="judge file written by flightdeck judge")


def fork(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("trajectory", help="cassette directory")
    parser.add_argument("--step", type=int, required=True, help="first step to run live")
    parser.add_argument("--fault", required=True, help="fault to inject at that step")


def ui(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--port", type=int, default=8000, help="port on 127.0.0.1 (default 8000)")
    parser.add_argument("--dist", default="ui/dist", help="built UI folder (default ui/dist)")


def gateway(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--port", type=int, help="port on 127.0.0.1 (default from flightdeck.toml)")
    parser.add_argument("--task", help="host one trajectory of this task for process mode")
    parser.add_argument(
        "--mode", choices=("record", "replay"), default="record", help="cassette mode (default record)"
    )
    parser.add_argument("--corpus", default="process", help="corpus to record into or replay from")
    parser.add_argument("--plan", default="clean", help="fault plan (default clean)")
    parser.add_argument("--seed", type=int, default=MASTER_SEED, help=f"seed (default {MASTER_SEED})")
    parser.add_argument("--trial", type=int, default=0, help="trial index (default 0)")
    _provider(parser)


def proxy(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--hub", required=True, help="gateway URL on 127.0.0.1, for example http://127.0.0.1:8765"
    )
    parser.add_argument("--token", required=True, help="trajectory token issued by the gateway")
    parser.add_argument(
        "--upstream", help="URL of a Streamable HTTP MCP server to front, in place of a server command"
    )
    parser.add_argument(
        "--port", type=int, help="with --upstream: port on 127.0.0.1 to listen on (default: a free port)"
    )
    parser.add_argument("server_command", nargs=argparse.REMAINDER, help="-- <tool server command>")


ADDERS: Final[dict[str, Callable[[argparse.ArgumentParser], None]]] = {
    "record": record,
    "replay": replay,
    "run": run,
    "gate": gate,
    "diff": diff,
    "report": report,
    "gc": gc,
    "scan": scan,
    "label-export": label_export,
    "judge": judge,
    "judge-agreement": judge_agreement,
    "fork": fork,
    "ui": ui,
    "gateway": gateway,
    "proxy": proxy,
}
