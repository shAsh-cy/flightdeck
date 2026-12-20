"""The CLI exposes every documented subcommand with --json and documented exit codes."""

from __future__ import annotations

import json

import pytest

from flightdeck.cli.main import SUBCOMMANDS, main
from flightdeck.contracts.exit_codes import ExitCode

DOCUMENTED = {
    "doctor",
    "record",
    "replay",
    "run",
    "gate",
    "diff",
    "report",
    "gc",
    "scan",
    "label-export",
    "judge",
    "judge-agreement",
    "fork",
    "ui",
    "gateway",
    "proxy",
}


def test_every_documented_subcommand_exists() -> None:
    assert set(SUBCOMMANDS) == DOCUMENTED


def test_unknown_subcommand_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["no-such-command"]) == ExitCode.USAGE


def test_help_exits_ok(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--help"]) == ExitCode.OK


def test_gate_exit_codes_are_fixed() -> None:
    assert (ExitCode.OK, ExitCode.REGRESSION, ExitCode.INCONCLUSIVE, ExitCode.ERROR) == (0, 1, 2, 3)


def test_unimplemented_subcommands_report_not_implemented_as_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["fork", "cassettes/x", "--step", "1", "--fault", "timeout", "--json"]) == ExitCode.ERROR
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"] == "not_implemented"


def test_typed_errors_become_exit_code_three(capsys: pytest.CaptureFixture[str]) -> None:
    import argparse

    from flightdeck.cli.commands import run_boundary
    from flightdeck.contracts.errors import ConfigError

    def broken(_args: argparse.Namespace) -> ExitCode:
        raise ConfigError("bad config")

    assert run_boundary(broken, argparse.Namespace(json=False)) == ExitCode.ERROR
    assert "bad config" in capsys.readouterr().out
